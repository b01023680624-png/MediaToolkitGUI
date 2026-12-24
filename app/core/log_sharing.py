"""Privacy-safe log redaction, compact chat formatting, HTTPS paste upload, and GitHub issue sharing."""

from __future__ import annotations

import platform
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

from app.core.progress import is_progress_bar_line
from app.core.queue_manager import MediaJob
from app.core.updater import parse_github_repo
from app.version import APP_NAME, APP_VERSION

USER_AGENT = f"MediaToolkitGUI/{APP_VERSION}"

# Patterns for automatic privacy redaction before sharing logs
_KEY_FLAG_RE = re.compile(r'(--key\s+)(?:"[^"]+"|\'[^\']+\'|\S+)', re.IGNORECASE)
_HEX_KEY_PAIR_RE = re.compile(r"\b[0-9a-fA-F]{32}:[0-9a-fA-F]{32}\b")
_SENSITIVE_HEADER_RE = re.compile(
    r'(-H\s+["\']?)((?:Authorization|Proxy-Authorization|Cookie|Set-Cookie|X-Api-Key|X-Auth-Token|Token)\s*:\s*)([^"\']+)(["\']?)',
    re.IGNORECASE,
)
_URL_TOKEN_PARAM_RE = re.compile(
    r"((?:[?&~])(?:token|hmac|sig|signature|pathsig|auth|exp|psid|acl|key|apikey|api_key)=)([^&~\s\"'/]+)",
    re.IGNORECASE,
)


def redact_sensitive_log_text(text: str) -> str:
    """Redact decryption keys, auth/cookie headers, and signed URL tokens while keeping debugging context."""
    out = _KEY_FLAG_RE.sub(r"\1<REDACTED_KEY>", text)
    out = _HEX_KEY_PAIR_RE.sub("<REDACTED_KID:KEY>", out)
    out = _SENSITIVE_HEADER_RE.sub(r"\1\2<REDACTED>\4", out)
    out = _URL_TOKEN_PARAM_RE.sub(r"\1<REDACTED>", out)
    return out


def build_shareable_log(
    job: MediaJob,
    *,
    compact: bool = True,
    redact: bool = True,
    max_lines: int = 160,
) -> str:
    """Build a clean, optionally redacted diagnostic log ready for upload or direct chat paste."""
    header = [
        f"=== {APP_NAME} v{APP_VERSION} ({platform.system()} {platform.release()}) ===",
        f"Time:    {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"Job:     {job.title} (ID: {job.job_id})",
        f"Tool:    {job.tool_kind}",
        f"Status:  {job.status.value} ({job.progress:.1f}%)",
        f"Detail:  {job.detail}",
    ]
    if job.active_phase:
        header.append(f"Phase:   {job.active_phase}")
    if job.download_plan is not None:
        header.append(f"Tracks:  {job.download_plan.track_summary_text()}")
    header.append(f"Command: {job.command_preview}")
    header.append("-" * 60)

    if compact:
        body: list[str] = []
        last_prog: str | None = None
        for line in job.logs:
            if is_progress_bar_line(line):
                last_prog = line
                continue
            if last_prog is not None:
                body.append(last_prog)
                last_prog = None
            body.append(line)
        if last_prog is not None:
            body.append(last_prog)
        if len(body) > max_lines:
            omitted = len(body) - max_lines
            body = body[:25] + [f"... ({omitted} intermediate lines omitted) ..."] + body[-(max_lines - 25) :]
    else:
        body = list(job.logs)

    full = "\n".join(header + body) + "\n"
    return redact_sensitive_log_text(full) if redact else full


def upload_log_paste(content: str, timeout: float = 12.0) -> tuple[str, str]:
    """Upload log text to an HTTPS paste host (paste.rs with dpaste.com fallback). Returns (url, provider)."""
    payload = content.strip()
    if not payload:
        raise ValueError("Log content is empty.")

    errors: list[str] = []

    # 1. paste.rs (simple raw POST -> returns short https://paste.rs/<id> URL)
    try:
        req = urllib.request.Request(
            "https://paste.rs/",
            data=(payload + "\n").encode("utf-8"),
            headers={"User-Agent": USER_AGENT, "Content-Type": "text/plain; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            url = resp.read().decode("utf-8", errors="replace").strip()
            if url.startswith("http"):
                return url, "paste.rs"
    except Exception as exc:
        errors.append(f"paste.rs: {exc}")

    # 2. dpaste.com API v2 (7-day expiry -> returns https://dpaste.com/<id>)
    try:
        form = urllib.parse.urlencode(
            {"content": payload, "syntax": "text", "expiry_days": "7"}
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://dpaste.com/api/v2/",
            data=form,
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            url = resp.read().decode("utf-8", errors="replace").strip()
            if url.startswith("http"):
                return url, "dpaste.com"
    except Exception as exc:
        errors.append(f"dpaste.com: {exc}")

    raise RuntimeError("Could not upload log online (" + "; ".join(errors) + ")")


def build_github_issue_url(repo: str, title: str, log_body: str) -> str:
    """Build a pre-filled GitHub New Issue URL for sending a diagnostic log directly to the repo."""
    parsed = parse_github_repo(repo)
    slug = f"{parsed[0]}/{parsed[1]}" if parsed else "b01023680624-png/MediaToolkitGUI"
    max_body = 5200
    trimmed = log_body
    if len(trimmed) > max_body:
        trimmed = trimmed[:max_body] + "\n... (truncated for URL length)"
    md_body = f"### Diagnostic Log\n\n```text\n{trimmed}\n```\n"
    query = urllib.parse.urlencode({"title": title[:120], "body": md_body})
    return f"https://github.com/{slug}/issues/new?{query}"
