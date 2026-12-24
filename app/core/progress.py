"""Real-time CLI stdout/stderr progress and status parsers."""

from __future__ import annotations

import re
from dataclasses import dataclass

ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

# FFmpeg duration & time patterns
FFMPEG_DURATION_RE = re.compile(r"Duration:\s*(\d{2}):(\d{2}):(\d{2}(?:\.\d+)?)")
FFMPEG_TIME_RE = re.compile(r"time=(\d{2}):(\d{2}):(\d{2}(?:\.\d+)?)")
FFMPEG_SPEED_RE = re.compile(r"speed=\s*([0-9.]+x)")

# N_m3u8DL-RE patterns:
# Real redirected output example:
# "Vid 1920x1080 ━━━━━━━━━━━━━━━━━━ 5/8 62.50% 41.31KB/66.09KB41.31KBps00:00:00"
PERCENT_RE = re.compile(r"(?<!\d)(\d{1,3}(?:\.\d+)?)\s*%")
FRACTION_RE = re.compile(r"(?<!\d)(\d+)\s*/\s*(\d+)(?!\d)")
SIZE_PAIR_RE = re.compile(
    r"(\d+(?:\.\d+)?\s*(?:B|KB|MB|GB|KiB|MiB|GiB)\s*/\s*\d+(?:\.\d+)?\s*(?:B|KB|MB|GB|KiB|MiB|GiB))",
    re.IGNORECASE,
)
SPEED_RE = re.compile(
    r"(-?\d+(?:\.\d+)?\s*(?:KB|MB|GB|KiB|MiB|GiB|B)(?:/s|ps))",
    re.IGNORECASE,
)
ETA_RE = re.compile(r"(\d{2}:\d{2}:\d{2})")
TRACK_RE = re.compile(r"\b(Vid|Aud|Sub)\b")


def strip_ansi(text: str) -> str:
    """Remove ANSI color/cursor escape codes from CLI output."""
    return ANSI_ESCAPE_RE.sub("", text)


def split_cli_frames(text: str) -> list[str]:
    """Split glued Spectre.Console / N_m3u8DL-RE output chunks into clean readable frames."""
    cleaned = strip_ansi(text).replace("\r\n", "\n").replace("\r", "\n")
    # Insert newlines before N_m3u8DL-RE timestamps ("01:26:06.434 INFO :") and progress bars ("Vid ... ━━━" or "---")
    cleaned = re.sub(r"(?<!\n)(\d{2}:\d{2}:\d{2}\.\d{3}\s+(?:INFO|WARN|ERROR|DEBUG)\s*:)", r"\n\1", cleaned)
    cleaned = re.sub(r"(?<!\n)((?:Vid|Aud|Sub)\s+(?:(?!--)[^\n━]){0,60}(?:━{3,}|-{5,}))", r"\n\1", cleaned)
    return [line.strip() for line in cleaned.split("\n") if line.strip()]


PROGRESS_BAR_LINE_RE = re.compile(
    r"^(?:Vid|Aud|Sub)\s+.*(?:━{3,}|-{5,})|^frame=\s*\d+.*time=\d{2}:\d{2}:\d{2}",
    re.IGNORECASE,
)
LOG_TIMESTAMP_LEVEL_RE = re.compile(r"^\d{2}:\d{2}:\d{2}(?:\.\d{3})?\s+(INFO|WARN|ERROR|DEBUG)\s*:", re.IGNORECASE)


def is_progress_bar_line(line: str) -> bool:
    """Return True if a line is a noisy live progress-bar tick rather than a lifecycle/event message."""
    stripped = line.strip()
    if not stripped:
        return False
    if LOG_TIMESTAMP_LEVEL_RE.match(stripped):
        return False
    return bool(PROGRESS_BAR_LINE_RE.match(stripped))


def classify_log_line(line: str) -> str:
    """Classify a log line into 'command' | 'stage' | 'error' | 'warn' | 'info' | 'progress' | 'other'."""
    stripped = line.strip()
    if not stripped:
        return "other"
    if stripped.startswith("$ "):
        return "command"
    if stripped.startswith("--- ") and stripped.endswith(" ---"):
        return "stage"
    if is_progress_bar_line(stripped):
        return "progress"
    low = stripped.lower()
    if (
        stripped.startswith("[ERROR]")
        or " error:" in low
        or " error :" in low
        or low.startswith("error:")
        or "failed" in low
        or "segment count check not pass" in low
        or "traceback" in low
    ):
        return "error"
    if " warn " in low or " warn:" in low or low.startswith("warn"):
        return "warn"
    if " info " in low or " info:" in low or low.startswith("info"):
        return "info"
    return "other"


def hms_to_seconds(hours: str, minutes: str, seconds: str) -> float:
    return int(hours) * 3600.0 + int(minutes) * 60.0 + float(seconds)


@dataclass
class ProgressUpdate:
    """Parsed progress snapshot for a running job."""

    percent: float | None = None
    detail: str = ""
    phase: str = ""  # "" | "downloading" | "merging" | "decrypting" | "muxing"


class ProgressParser:
    """Stateful parser tracking duration, active phase, and live progress for a single tool job."""

    def __init__(self, tool_kind: str) -> None:
        self.tool_kind = tool_kind.lower()
        self.total_duration_s: float | None = None
        self.last_percent: float = 0.0
        self._sticky_phase: str = ""
        self._sticky_phase_key: str = ""
        self._last_size_label: str = ""

    def feed(self, raw_line: str) -> ProgressUpdate | None:
        """Process one or more output frames and return the latest ProgressUpdate if progress changed."""
        frames = split_cli_frames(raw_line)
        latest: ProgressUpdate | None = None
        for frame in frames:
            upd = self._feed_single(frame)
            if upd is not None:
                latest = upd
        return latest

    def _feed_single(self, line: str) -> ProgressUpdate | None:
        if not line:
            return None
        if self.tool_kind == "ffmpeg":
            return self._parse_ffmpeg(line)
        if self.tool_kind == "n_m3u8dl_re":
            return self._parse_n_m3u8dl(line)
        if self.tool_kind == "mp4decrypt":
            return self._parse_mp4decrypt(line)
        return self._parse_generic(line)

    def _parse_ffmpeg(self, line: str) -> ProgressUpdate | None:
        dur_match = FFMPEG_DURATION_RE.search(line)
        if dur_match:
            total = hms_to_seconds(*dur_match.groups())
            if total > 0:
                self.total_duration_s = total

        time_match = FFMPEG_TIME_RE.search(line)
        if time_match:
            current = hms_to_seconds(*time_match.groups())
            speed_match = FFMPEG_SPEED_RE.search(line)
            speed_str = f" • {speed_match.group(1)}" if speed_match else ""
            if self.total_duration_s and self.total_duration_s > 0:
                pct = max(0.0, min(100.0, (current / self.total_duration_s) * 100.0))
                self.last_percent = pct
                return ProgressUpdate(
                    percent=pct,
                    detail=f"{pct:.1f}% ({time_match.group(0)}{speed_str})",
                )
            return ProgressUpdate(percent=None, detail=f"{time_match.group(0)}{speed_str}")
        return None

    def _parse_n_m3u8dl(self, line: str) -> ProgressUpdate | None:
        lower = line.lower()

        # Check explicit post-download / lifecycle stage messages FIRST so they are never
        # masked by glued Spectre.Console 100% progress bar redraws!
        if "start downloading" in lower:
            self._sticky_phase = ""
            self._sticky_phase_key = "downloading"
            self.last_percent = 0.0
            return ProgressUpdate(percent=0.0, detail="Starting download...", phase="downloading")
        if "decrypting" in lower or ("decrypt" in lower and "info" in lower):
            size_hint = f" ({self._last_size_label})" if self._last_size_label else ""
            self._sticky_phase = f"Decrypting with mp4decrypt{size_hint} — please wait..."
            self._sticky_phase_key = "decrypting"
            return ProgressUpdate(
                percent=max(99.0, self.last_percent),
                detail=self._sticky_phase,
                phase="decrypting",
            )
        if "binary merging" in lower or "ffmpeg merging" in lower or "merging..." in lower:
            size_hint = f" ({self._last_size_label})" if self._last_size_label else ""
            self._sticky_phase = f"Merging downloaded segments{size_hint} — please wait..."
            self._sticky_phase_key = "merging"
            return ProgressUpdate(
                percent=max(99.0, self.last_percent),
                detail=self._sticky_phase,
                phase="merging",
            )
        if "muxing" in lower or "muxafterdone" in lower:
            self._sticky_phase = "Muxing streams with FFmpeg..."
            self._sticky_phase_key = "muxing"
            return ProgressUpdate(
                percent=max(99.0, self.last_percent),
                detail=self._sticky_phase,
                phase="muxing",
            )
        if "loading url" in lower or "parsing streams" in lower:
            return ProgressUpdate(percent=None, detail="Parsing stream playlist...")

        pct_match = PERCENT_RE.search(line)
        frac_match = FRACTION_RE.search(line)
        size_match = SIZE_PAIR_RE.search(line)
        speed_match = SPEED_RE.search(line)
        track_match = TRACK_RE.search(line)

        if size_match:
            self._last_size_label = size_match.group(1).replace(" ", "").split("/")[-1]
        else:
            single_size = re.search(r"(\d+(?:\.\d+)?\s*(?:MB|GB|MiB|GiB))(?![p/])", line, re.IGNORECASE)
            if single_size:
                self._last_size_label = single_size.group(1).replace(" ", "")

        # While merging/decrypting/muxing, N_m3u8DL-RE keeps redrawing "1916/1916 100.00%".
        # Keep the active merge/decrypt status visible instead of reverting to a frozen 100%!
        if self._sticky_phase and pct_match:
            pct = float(pct_match.group(1))
            if pct >= 99.0:
                return ProgressUpdate(
                    percent=max(99.0, self.last_percent),
                    detail=self._sticky_phase,
                    phase=self._sticky_phase_key,
                )
            # A genuinely new lower-percentage stream started downloading
            self._sticky_phase = ""
            self._sticky_phase_key = "downloading"

        # Find ETA after the percentage/speed, avoiding leading log timestamps
        eta_str = ""
        if pct_match:
            tail = line[pct_match.end() :]
            eta_m = ETA_RE.search(tail)
            if eta_m:
                eta_str = f"ETA {eta_m.group(1)}"

        speed_val = ""
        if speed_match:
            raw_speed = speed_match.group(1).strip()
            if not raw_speed.startswith("-"):
                speed_val = raw_speed

        track_prefix = f"{track_match.group(1)} " if track_match else ""

        if pct_match:
            pct = max(0.0, min(100.0, float(pct_match.group(1))))
            self.last_percent = pct
            parts = [f"{track_prefix}{pct:.1f}%".strip()]
            if frac_match:
                done, total = int(frac_match.group(1)), int(frac_match.group(2))
                if total > 0 and done <= total:
                    parts.append(f"{done}/{total}")
            if size_match:
                parts.append(size_match.group(1).replace(" ", ""))
            if speed_val:
                parts.append(speed_val)
            if eta_str:
                parts.append(eta_str)
            return ProgressUpdate(percent=pct, detail=" • ".join(parts), phase="downloading")

        if frac_match and ("━" in line or "-----" in line):
            done, total = int(frac_match.group(1)), int(frac_match.group(2))
            if total > 0 and done <= total:
                pct = max(0.0, min(100.0, (done / total) * 100.0))
                self.last_percent = pct
                parts = [f"{track_prefix}{done}/{total} ({pct:.1f}%)".strip()]
                if speed_val:
                    parts.append(speed_val)
                return ProgressUpdate(percent=pct, detail=" • ".join(parts), phase="downloading")

        return None

    def _parse_mp4decrypt(self, line: str) -> ProgressUpdate | None:
        pct_match = PERCENT_RE.search(line)
        if pct_match:
            pct = max(0.0, min(100.0, float(pct_match.group(1))))
            self.last_percent = pct
            return ProgressUpdate(percent=pct, detail=f"Decrypting {pct:.1f}%", phase="decrypting")
        if set(line) <= {".", "=", ">", "[", "]", " "}:
            return ProgressUpdate(percent=None, detail="Decrypting...", phase="decrypting")
        return None

    def _parse_generic(self, line: str) -> ProgressUpdate | None:
        pct_match = PERCENT_RE.search(line)
        if pct_match:
            pct = max(0.0, min(100.0, float(pct_match.group(1))))
            self.last_percent = pct
            return ProgressUpdate(percent=pct, detail=f"{pct:.1f}%")
        return None
