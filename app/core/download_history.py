"""Persistent download history and smart duplicate detection (Queue + History + Disk)."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.core.commands import sanitize_filename

if TYPE_CHECKING:
    from app.core.queue_manager import MediaJob

_MAX_HISTORY_ENTRIES = 1000

# Volatile signed-token query parameter names that change every time a stream URL is refreshed.
_VOLATILE_QUERY_KEYS = {
    "auth",
    "e",
    "exp",
    "expires",
    "h",
    "hdnts",
    "hmac",
    "key-pair-id",
    "nonce",
    "pathsig",
    "policy",
    "psid",
    "rh",
    "sig",
    "signature",
    "st",
    "t",
    "timestamp",
    "token",
    "ts",
    "x-amz-credential",
    "x-amz-date",
    "x-amz-expires",
    "x-amz-security-token",
    "x-amz-signature",
    "x-amz-signedheaders",
}

# Volatile path segments (e.g. Akamai/Vimeo /exp=...~hmac=.../ and /psid=.../)
_VOLATILE_PATH_SEG_RE = re.compile(
    r"^(exp|psid|hdnts|token|st|hmac|sig)=",
    re.IGNORECASE,
)

# Generic or auto-generated filenames that should NOT match unrelated streams by name alone.
_GENERIC_TITLES = {
    "stream",
    "playlist",
    "master",
    "index",
    "manifest",
    "video",
    "audio",
    "download",
}
_AUTO_STAMP_RE = re.compile(r"^[a-z0-9_-]+_\d{8}_\d{6}$", re.IGNORECASE)


def normalize_stream_url(url: str) -> str:
    """Normalize a stream URL by stripping volatile signed tokens/timestamps while keeping identity."""
    raw = (url or "").strip().strip('"').strip("'")
    if not raw or not raw.lower().startswith(("http://", "https://")):
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw.lower()

    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()

    # Strip volatile Akamai/Vimeo token segments from the path
    clean_segments = [
        seg
        for seg in parts.path.split("/")
        if seg and not _VOLATILE_PATH_SEG_RE.match(seg)
    ]
    clean_path = "/" + "/".join(clean_segments)

    # Keep only stable query parameters, sorted for deterministic comparison
    stable_qs = [
        (k.lower(), v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in _VOLATILE_QUERY_KEYS
    ]
    stable_qs.sort()
    query = urlencode(stable_qs)

    return urlunsplit((scheme, netloc, clean_path, query, ""))


def normalize_title(name: str) -> str:
    """Normalize an explicit output title for duplicate matching, returning '' for generic/auto names."""
    raw = (name or "").strip()
    if not raw:
        return ""
    # Strip trailing video extensions if present
    raw = re.sub(r"\.(mp4|mkv|ts|m4a|mov|webm)$", "", raw, flags=re.IGNORECASE).strip()
    if _AUTO_STAMP_RE.match(raw):
        return ""
    safe = sanitize_filename(raw).lower()
    collapsed = re.sub(r"[\s_\-]+", " ", safe).strip()
    if len(collapsed) < 3 or collapsed in _GENERIC_TITLES:
        return ""
    return collapsed


def _format_size(num_bytes: int) -> str:
    if num_bytes <= 0:
        return ""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return ""


@dataclass
class HistoryEntry:
    """One recorded download in persistent download_history.json."""

    job_id: str
    title: str
    url: str
    normalized_url: str
    normalized_title: str
    save_dir: str = ""
    output_path: str = ""
    status: str = "Added"
    added_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HistoryEntry":
        url = str(data.get("url", ""))
        title = str(data.get("title", ""))
        return cls(
            job_id=str(data.get("job_id", "")),
            title=title,
            url=url,
            normalized_url=str(data.get("normalized_url") or normalize_stream_url(url)),
            normalized_title=str(data.get("normalized_title") or normalize_title(title)),
            save_dir=str(data.get("save_dir", "")),
            output_path=str(data.get("output_path", "")),
            status=str(data.get("status", "Added")),
            added_at=str(data.get("added_at", "")),
            updated_at=str(data.get("updated_at", "")),
        )


@dataclass
class DuplicateMatch:
    """Describes an existing queue job, past download history entry, or file on disk."""

    source: str  # "queue" | "history" | "file"
    reason: str
    title: str
    status: str
    when: str = ""
    job_id: str = ""
    output_path: str = ""
    file_size_bytes: int = 0

    def banner_text(self) -> str:
        details: list[str] = [self.status]
        if self.when:
            details.append(self.when)
        if self.file_size_bytes > 0:
            details.append(_format_size(self.file_size_bytes))
        details.append(self.reason)
        where = "in Queue" if self.source == "queue" else (
            "on disk" if self.source == "file" else "in History"
        )
        return f'Already added before ({where}): "{self.title}"  •  {" • ".join(details)}'

    def dialog_text(self) -> str:
        lines = [
            f'You already added or downloaded "{self.title}" before.',
            "",
            f"Match: {self.reason}",
            f"Status: {self.status}",
        ]
        if self.when:
            lines.append(f"When: {self.when}")
        if self.output_path:
            size_str = f" ({_format_size(self.file_size_bytes)})" if self.file_size_bytes > 0 else ""
            lines.append(f"File: {self.output_path}{size_str}")
        if self.source == "queue":
            lines.append("")
            lines.append(
                "Tip: Click 'View Existing Job' to check, resume, or update that job instead of adding a duplicate."
            )
        return "\n".join(lines)


class DownloadHistory:
    """Stores past submitted/completed downloads on disk and checks for duplicates."""

    def __init__(self, history_path: Path) -> None:
        self.history_path = Path(history_path)
        self._entries: list[HistoryEntry] = []
        self.load()

    def load(self) -> None:
        self._entries = []
        if not self.history_path.is_file():
            return
        try:
            raw = json.loads(self.history_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, list):
            return
        for item in raw:
            if isinstance(item, dict):
                self._entries.append(HistoryEntry.from_dict(item))

    def save(self) -> None:
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            data = [e.to_dict() for e in self._entries[-_MAX_HISTORY_ENTRIES:]]
            tmp = self.history_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.replace(self.history_path)
        except OSError:
            pass

    def entries(self) -> list[HistoryEntry]:
        return list(self._entries)

    def clear(self) -> None:
        self._entries.clear()
        self.save()

    def record_job(self, job: MediaJob) -> None:
        """Record a newly submitted download job into persistent history."""
        if job.tool_kind != "n_m3u8dl_re":
            return
        url = ""
        title = job.title.removeprefix("Download: ").strip()
        save_dir = job.working_dir or job.output_hint
        output_path = ""
        if job.download_plan is not None:
            url = job.download_plan.options.input_source
            title = job.download_plan.save_name or title
            save_dir = job.download_plan.save_dir or save_dir
            output_path = job.download_plan.final_output_path or ""
        elif job.args:
            for a in job.args:
                if a.lower().startswith(("http://", "https://")):
                    url = a
                    break

        norm_url = normalize_stream_url(url)
        norm_title = normalize_title(title)
        if not norm_url and not norm_title:
            return

        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        # Update existing entry for same job_id if already present
        for entry in self._entries:
            if entry.job_id == job.job_id:
                entry.title = title or entry.title
                entry.status = job.status.value
                if output_path:
                    entry.output_path = output_path
                entry.updated_at = now
                self.save()
                return

        self._entries.append(
            HistoryEntry(
                job_id=job.job_id,
                title=title or "Stream Download",
                url=url,
                normalized_url=norm_url,
                normalized_title=norm_title,
                save_dir=save_dir,
                output_path=output_path,
                status=job.status.value,
                added_at=now,
                updated_at=now,
            )
        )
        if len(self._entries) > _MAX_HISTORY_ENTRIES:
            self._entries = self._entries[-_MAX_HISTORY_ENTRIES:]
        self.save()

    def update_job_status(self, job: MediaJob) -> None:
        """Keep persistent history status and final output path synchronized with queue updates."""
        if job.tool_kind != "n_m3u8dl_re":
            return
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        output_path = ""
        if job.download_plan is not None:
            output_path = job.download_plan.final_output_path or ""
        for entry in reversed(self._entries):
            if entry.job_id == job.job_id:
                changed = False
                if entry.status != job.status.value:
                    entry.status = job.status.value
                    changed = True
                if output_path and entry.output_path != output_path:
                    entry.output_path = output_path
                    changed = True
                if job.download_plan is not None and job.download_plan.save_name:
                    new_t = job.download_plan.save_name
                    if entry.title != new_t:
                        entry.title = new_t
                        entry.normalized_title = normalize_title(new_t)
                        changed = True
                if changed:
                    entry.updated_at = now
                    self.save()
                return

    def find_duplicate(
        self,
        *,
        url: str,
        save_name: str,
        save_dir: str,
        mux_format: str = "mp4",
        queue_jobs: list[MediaJob] | None = None,
    ) -> DuplicateMatch | None:
        """Check current Queue, persistent DownloadHistory, and output folder for duplicates."""
        norm_url = normalize_stream_url(url)
        norm_title = normalize_title(save_name)

        # 1. Check existing jobs in the Queue first (most actionable — user can click View Existing Job!)
        for job in reversed(queue_jobs or []):
            if job.tool_kind != "n_m3u8dl_re":
                continue
            j_url = ""
            j_title = job.title.removeprefix("Download: ").strip()
            j_out = ""
            if job.download_plan is not None:
                j_url = job.download_plan.options.input_source
                j_title = job.download_plan.save_name or j_title
                j_out = job.download_plan.final_output_path or ""
            elif job.args:
                for a in job.args:
                    if a.lower().startswith(("http://", "https://")):
                        j_url = a
                        break

            url_match = bool(norm_url and normalize_stream_url(j_url) == norm_url)
            title_match = bool(norm_title and normalize_title(j_title) == norm_title)
            if url_match or title_match:
                if url_match and title_match:
                    reason = "Same stream URL & title"
                elif url_match:
                    reason = "Same stream URL"
                else:
                    reason = "Same output title"
                fsize = 0
                if j_out and Path(j_out).is_file():
                    try:
                        fsize = Path(j_out).stat().st_size
                    except OSError:
                        pass
                return DuplicateMatch(
                    source="queue",
                    reason=reason,
                    title=j_title or job.title,
                    status=job.status.value,
                    when=f"Today {job.created_at}" if job.created_at else "",
                    job_id=job.job_id,
                    output_path=j_out,
                    file_size_bytes=fsize,
                )

        # 2. Check persistent download history (even if previously removed from Queue!)
        for entry in reversed(self._entries):
            url_match = bool(norm_url and entry.normalized_url == norm_url)
            title_match = bool(norm_title and entry.normalized_title == norm_title)
            if url_match or title_match:
                if url_match and title_match:
                    reason = "Same stream URL & title"
                elif url_match:
                    reason = "Same stream URL"
                else:
                    reason = "Same output title"
                fsize = 0
                if entry.output_path and Path(entry.output_path).is_file():
                    try:
                        fsize = Path(entry.output_path).stat().st_size
                    except OSError:
                        pass
                return DuplicateMatch(
                    source="history",
                    reason=reason,
                    title=entry.title,
                    status=entry.status,
                    when=entry.updated_at or entry.added_at,
                    output_path=entry.output_path,
                    file_size_bytes=fsize,
                )

        # 3. Check if an output file with the exact same name already exists on disk!
        if norm_title and save_dir:
            out_dir = Path(save_dir)
            if out_dir.is_dir():
                safe = sanitize_filename(save_name)
                exts = [mux_format.lower()] if mux_format else []
                for ext in ("mp4", "mkv"):
                    if ext not in exts:
                        exts.append(ext)
                for ext in exts:
                    cand = out_dir / f"{safe}.{ext}"
                    if cand.is_file():
                        try:
                            size = cand.stat().st_size
                        except OSError:
                            size = 0
                        if size > 0:
                            mtime = datetime.fromtimestamp(cand.stat().st_mtime).strftime(
                                "%Y-%m-%d %H:%M"
                            )
                            return DuplicateMatch(
                                source="file",
                                reason="Output file already exists in Save Folder",
                                title=cand.name,
                                status="Saved on disk",
                                when=mtime,
                                output_path=str(cand),
                                file_size_bytes=size,
                            )

        return None
