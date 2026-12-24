"""Real-time CLI stdout/stderr progress and status parsers."""

from __future__ import annotations

import re
from dataclasses import dataclass

ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

# FFmpeg duration & time patterns
FFMPEG_DURATION_RE = re.compile(r"Duration:\s*(\d{2}):(\d{2}):(\d{2}(?:\.\d+)?)")
FFMPEG_TIME_RE = re.compile(r"time=(\d{2}):(\d{2}):(\d{2}(?:\.\d+)?)")
FFMPEG_SPEED_RE = re.compile(r"speed=\s*([0-9.]+x)")

# N_m3u8DL-RE percentage / speed patterns (e.g. "45.67% 12.34MB/s" or "120/250 48.00%")
PERCENT_RE = re.compile(r"(?<!\d)(\d{1,3}(?:\.\d+)?)\s*%")
SPEED_RE = re.compile(r"(\d+(?:\.\d+)?\s*(?:KB|MB|GB|KiB|MiB|GiB|B)/s)", re.IGNORECASE)
FRACTION_RE = re.compile(r"(?<!\d)(\d+)\s*/\s*(\d+)(?!\d)")


def strip_ansi(text: str) -> str:
    """Remove ANSI color/cursor escape codes from CLI output."""
    return ANSI_ESCAPE_RE.sub("", text)


def hms_to_seconds(hours: str, minutes: str, seconds: str) -> float:
    return int(hours) * 3600.0 + int(minutes) * 60.0 + float(seconds)


@dataclass
class ProgressUpdate:
    """Parsed progress snapshot for a running job."""

    percent: float | None = None
    detail: str = ""


class ProgressParser:
    """Stateful parser tracking duration and live progress for a single tool job."""

    def __init__(self, tool_kind: str) -> None:
        self.tool_kind = tool_kind.lower()
        self.total_duration_s: float | None = None
        self.last_percent: float = 0.0

    def feed(self, raw_line: str) -> ProgressUpdate | None:
        """Process a single output line and return a ProgressUpdate if progress changed."""
        line = strip_ansi(raw_line).strip()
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
        pct_match = PERCENT_RE.search(line)
        speed_match = SPEED_RE.search(line)
        speed_str = f" • {speed_match.group(1)}" if speed_match else ""

        if pct_match:
            pct = max(0.0, min(100.0, float(pct_match.group(1))))
            self.last_percent = pct
            return ProgressUpdate(percent=pct, detail=f"{pct:.1f}%{speed_str}")

        frac_match = FRACTION_RE.search(line)
        if frac_match:
            done, total = int(frac_match.group(1)), int(frac_match.group(2))
            if total > 0 and done <= total:
                pct = max(0.0, min(100.0, (done / total) * 100.0))
                self.last_percent = pct
                return ProgressUpdate(
                    percent=pct, detail=f"{done}/{total} ({pct:.1f}%){speed_str}"
                )

        lower = line.lower()
        if "mux" in lower or "merging" in lower:
            return ProgressUpdate(percent=self.last_percent, detail="Muxing streams...")
        if "decrypt" in lower:
            return ProgressUpdate(percent=self.last_percent, detail="Decrypting...")
        return None

    def _parse_mp4decrypt(self, line: str) -> ProgressUpdate | None:
        pct_match = PERCENT_RE.search(line)
        if pct_match:
            pct = max(0.0, min(100.0, float(pct_match.group(1))))
            self.last_percent = pct
            return ProgressUpdate(percent=pct, detail=f"Decrypting {pct:.1f}%")
        # mp4decrypt --show-progress outputs dots or "===>" progress bars
        if set(line) <= {".", "=", ">", "[", "]", " "}:
            return ProgressUpdate(percent=None, detail="Decrypting...")
        return None

    def _parse_generic(self, line: str) -> ProgressUpdate | None:
        pct_match = PERCENT_RE.search(line)
        if pct_match:
            pct = max(0.0, min(100.0, float(pct_match.group(1))))
            self.last_percent = pct
            return ProgressUpdate(percent=pct, detail=f"{pct:.1f}%")
        return None
