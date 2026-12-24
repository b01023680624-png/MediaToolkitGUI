"""In-app self-updater supporting GitHub repositories, GitHub Releases, and direct ZIP/EXE URLs."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app.version import APP_VERSION

USER_AGENT = f"MediaToolkitGUI/{APP_VERSION}"

# Paths that must NEVER be overwritten or deleted when applying a source update
PROTECTED_TOP_LEVEL = {".venv", "tools", "build", "dist", ".git", ".pytest_cache"}


@dataclass
class UpdateCheckResult:
    """Result of checking a remote source for a newer MediaToolkit GUI version."""

    update_available: bool
    latest_label: str  # e.g. "v1.1.0" or "commit a1b2c3d"
    summary: str
    download_url: str
    asset_kind: str  # "zip" or "exe"
    release_id: str  # tag or commit sha stored after installing


def get_app_root() -> Path:
    """Return the root directory of the installed application."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def parse_github_repo(source: str) -> tuple[str, str] | None:
    """Extract (owner, repo) from 'owner/repo' or 'https://github.com/owner/repo'."""
    s = source.strip().rstrip("/")
    if not s:
        return None
    if s.endswith(".git"):
        s = s[:-4]
    # Direct archive/release URLs should not be treated as bare repo pointers
    if any(part in s.lower() for part in ("/releases/download/", "/archive/", ".zip", ".exe")):
        return None
    m = re.match(r"^(?:https?://github\.com/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$", s)
    if m:
        return m.group(1), m.group(2)
    return None


def _parse_version_tuple(tag: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", tag)
    return tuple(int(n) for n in nums) if nums else (0,)


def _http_json(url: str, timeout: float = 20.0) -> object:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download_to_file(
    url: str,
    dest: Path,
    log_cb: Callable[[str], None] | None = None,
    timeout: float = 90.0,
) -> None:
    # Support local file paths or file:// URLs for easy offline/LAN updates
    local_candidate = Path(url[7:] if url.startswith("file://") else url)
    if not url.startswith(("http://", "https://")) and local_candidate.is_file():
        shutil.copy2(local_candidate, dest)
        if log_cb:
            log_cb(f"Copied local update package: {local_candidate.name}")
        return

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        last_pct = -1
        while True:
            chunk = resp.read(1024 * 128)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if log_cb and total > 0:
                pct = int((done * 100) / total)
                if pct >= last_pct + 10 or pct == 100:
                    last_pct = pct
                    log_cb(f"Downloading update... {pct}% ({done / (1024 * 1024):.1f} MB)")


def _pick_release_asset(assets: list[dict], frozen: bool) -> tuple[str, str] | None:
    """Pick the best GitHub Release asset for the current OS and runtime mode."""
    is_win = sys.platform == "win32"
    is_mac = sys.platform == "darwin"

    if frozen:
        for asset in assets:
            name = str(asset.get("name", "")).lower()
            url = str(asset.get("browser_download_url", ""))
            if is_win and name.endswith(".exe"):
                return url, "exe"
            if is_win and "win" in name and name.endswith(".zip"):
                return url, "zip"
            if is_mac and ("mac" in name or "osx" in name) and name.endswith(".zip"):
                return url, "zip"
            if not is_win and not is_mac and "linux" in name and name.endswith(".zip"):
                return url, "zip"

    # Prefer portable/oneclick zip if uploaded
    for asset in assets:
        name = str(asset.get("name", "")).lower()
        url = str(asset.get("browser_download_url", ""))
        if name.endswith(".zip") and ("oneclick" in name or "source" in name or "mediatoolkit" in name):
            return url, "zip"
    return None


def check_for_update(
    update_source: str,
    branch: str = "main",
    installed_commit: str = "",
    frozen: bool | None = None,
) -> UpdateCheckResult:
    """Check GitHub Releases, GitHub branch commit, or a direct ZIP/EXE URL for updates."""
    src = update_source.strip()
    if not src:
        raise ValueError(
            "No update source configured yet. Enter a GitHub repo (e.g. username/MediaToolkitGUI) "
            "or a direct .zip download URL."
        )

    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    gh_repo = parse_github_repo(src)

    if gh_repo:
        owner, repo = gh_repo
        # 1. Check latest GitHub Release first
        try:
            rel = _http_json(f"https://api.github.com/repos/{owner}/{repo}/releases/latest")
            if isinstance(rel, dict) and rel.get("tag_name"):
                tag = str(rel["tag_name"])
                assets = rel.get("assets", []) if isinstance(rel.get("assets"), list) else []
                picked = _pick_release_asset(assets, is_frozen)
                zipball = str(rel.get("zipball_url", ""))
                dl_url, kind = picked if picked else (zipball, "zip")
                if installed_commit and installed_commit == tag:
                    is_newer = False
                else:
                    is_newer = (
                        _parse_version_tuple(tag) > _parse_version_tuple(APP_VERSION)
                        or bool(installed_commit and installed_commit != tag)
                    )
                if dl_url:
                    notes = str(rel.get("name") or tag).strip()
                    return UpdateCheckResult(
                        update_available=is_newer,
                        latest_label=tag,
                        summary=f"Release {notes}",
                        download_url=dl_url,
                        asset_kind=kind,
                        release_id=tag,
                    )
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise

        # 2. Fall back to latest commit on branch (works even with no GitHub Releases!)
        commit_data = _http_json(
            f"https://api.github.com/repos/{owner}/{repo}/commits/{branch}"
        )
        if not isinstance(commit_data, dict) or not commit_data.get("sha"):
            raise RuntimeError(f"Could not read latest commit for {owner}/{repo} ({branch}).")

        sha = str(commit_data["sha"])[:7]
        commit_msg = (
            str(commit_data.get("commit", {}).get("message", ""))
            .splitlines()[0]
            .strip()
        )
        zip_url = f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"
        is_newer = installed_commit != sha
        return UpdateCheckResult(
            update_available=is_newer,
            latest_label=f"{branch}@{sha}",
            summary=commit_msg or f"Latest commit on {branch}",
            download_url=zip_url,
            asset_kind="zip",
            release_id=sha,
        )

    # 3. Direct URL or local file path
    low = src.lower()
    kind = "exe" if low.endswith(".exe") else "zip"
    if not src.startswith(("http://", "https://", "file://")):
        p = Path(src).expanduser()
        if not p.is_file():
            raise ValueError(f"Local update file not found: {src}")
        return UpdateCheckResult(
            update_available=True,
            latest_label=p.name,
            summary=f"Local package ({p.stat().st_size / 1024:.0f} KB)",
            download_url=str(p.resolve()),
            asset_kind=kind,
            release_id=f"local:{p.stat().st_mtime_ns}",
        )

    return UpdateCheckResult(
        update_available=True,
        latest_label="Latest Package",
        summary=f"Direct package URL ({src})",
        download_url=src,
        asset_kind=kind,
        release_id=src,
    )


def _find_extracted_project_root(extract_dir: Path) -> Path:
    """Locate the directory containing main.py / app/ inside an extracted update zip."""
    if (extract_dir / "main.py").is_file() or (extract_dir / "app").is_dir():
        return extract_dir
    for child in extract_dir.iterdir():
        if child.is_dir():
            if (child / "main.py").is_file() or (child / "app").is_dir():
                return child
            # Handle double-nested folders (e.g. repo-main/MediaToolkitGUI/)
            for grand in child.iterdir():
                if grand.is_dir() and ((grand / "main.py").is_file() or (grand / "app").is_dir()):
                    return grand
    raise RuntimeError("Update archive does not contain main.py or app/ directory.")


def _find_extracted_executable(extract_dir: Path) -> Path | None:
    target_name = "mediatoolkitgui.exe" if sys.platform == "win32" else "mediatoolkitgui"
    for p in extract_dir.rglob("*"):
        if p.is_file() and p.name.lower() == target_name:
            return p
    return None


def apply_source_zip_update(
    zip_path: Path,
    app_root: Path,
    log_cb: Callable[[str], None] | None = None,
) -> bool:
    """Safely overlay updated Python source files onto app_root without touching tools/ or .venv/.

    Returns True if requirements.txt changed and dependencies should be synced.
    """
    req_before = (
        (app_root / "requirements.txt").read_text(encoding="utf-8")
        if (app_root / "requirements.txt").is_file()
        else ""
    )

    with tempfile.TemporaryDirectory() as tmp:
        extract_dir = Path(tmp) / "extracted"
        extract_dir.mkdir()
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)

        src_root = _find_extracted_project_root(extract_dir)
        updated_count = 0

        for item in src_root.iterdir():
            if item.name in PROTECTED_TOP_LEVEL:
                continue
            dest = app_root / item.name
            if item.is_dir():
                shutil.copytree(item, dest, dirs_exist_ok=True)
                updated_count += 1
            else:
                shutil.copy2(item, dest)
                if item.suffix in (".sh", ".command", ".desktop") and sys.platform != "win32":
                    dest.chmod(dest.stat().st_mode | stat.S_IEXEC)
                updated_count += 1

        if log_cb:
            log_cb(f"Updated {updated_count} item(s) in {app_root}")

    req_after = (
        (app_root / "requirements.txt").read_text(encoding="utf-8")
        if (app_root / "requirements.txt").is_file()
        else ""
    )
    return req_after.strip() != req_before.strip()


def apply_update(
    check: UpdateCheckResult,
    app_root: Path | None = None,
    log_cb: Callable[[str], None] | None = None,
    frozen: bool | None = None,
) -> dict[str, str]:
    """Download and apply an update. Returns {'mode': 'source'|'frozen_win'|'frozen_unix', 'script': ...}."""
    target_root = app_root or get_app_root()
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen

    with tempfile.TemporaryDirectory() as tmp:
        ext = ".exe" if check.asset_kind == "exe" else ".zip"
        downloaded = Path(tmp) / f"update_pkg{ext}"
        _download_to_file(check.download_url, downloaded, log_cb=log_cb)

        if not is_frozen:
            if check.asset_kind != "zip":
                raise RuntimeError("Running from Python source requires a .zip update package.")
            if log_cb:
                log_cb("Extracting and applying source update...")
            reqs_changed = apply_source_zip_update(downloaded, target_root, log_cb=log_cb)
            if reqs_changed:
                if log_cb:
                    log_cb("Updating Python dependencies from requirements.txt...")
                subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-r", str(target_root / "requirements.txt")],
                    check=False,
                    capture_output=True,
                )
            return {"mode": "source", "script": ""}

        # Frozen standalone executable update
        current_exe = Path(sys.executable).resolve()
        new_exe_source: Path | None = None
        if check.asset_kind == "exe":
            new_exe_source = downloaded
        else:
            extract_dir = Path(tmp) / "extracted"
            extract_dir.mkdir()
            with zipfile.ZipFile(downloaded, "r") as zf:
                zf.extractall(extract_dir)
            new_exe_source = _find_extracted_executable(extract_dir)
            if new_exe_source is None:
                raise RuntimeError(
                    "Downloaded ZIP does not contain a compiled MediaToolkitGUI executable. "
                    "Use a GitHub Release asset with the built executable, or run via START_WINDOWS.bat."
                )

        staged = current_exe.with_name(current_exe.name + ".new")
        shutil.copy2(new_exe_source, staged)
        if sys.platform != "win32":
            staged.chmod(staged.stat().st_mode | stat.S_IEXEC)
            os.replace(staged, current_exe)
            if log_cb:
                log_cb(f"Replaced executable: {current_exe}")
            return {"mode": "frozen_unix", "script": ""}

        # Windows cannot overwrite a running .exe; stage a tiny self-deleting swapper script with retries.
        # Clear PyInstaller's inherited _MEI/_PYI env vars so the new EXE unpacks its own fresh temp dir!
        bat_path = Path(tempfile.gettempdir()) / "mediatoolkit_apply_update.bat"
        bat_path.write_text(
            "@echo off\n"
            "setlocal\n"
            "set _MEIPASS=\n"
            "set _MEIPASS2=\n"
            "set _PYI_APPLICATION_HOME_DIR=\n"
            "set _PYI_ARCHIVE_FILE=\n"
            "set _PYI_PARENT_PROCESS_LEVEL=\n"
            "set _PYI_SPLASH_IPC=\n"
            "set PYTHONHOME=\n"
            "set PYTHONPATH=\n"
            "set RETRIES=0\n"
            ":retry\n"
            "timeout /t 1 /nobreak >nul\n"
            f'move /Y "{staged}" "{current_exe}" >nul 2>&1\n'
            "if errorlevel 1 (\n"
            "  set /a RETRIES+=1\n"
            "  if %RETRIES% LSS 15 goto retry\n"
            ")\n"
            f'start "" /D "{current_exe.parent}" "{current_exe}"\n'
            'del "%~f0"\n',
            encoding="utf-8",
        )
        if log_cb:
            log_cb("Update staged! App will restart to finish replacing MediaToolkitGUI.exe.")
        return {"mode": "frozen_win", "script": str(bat_path)}
