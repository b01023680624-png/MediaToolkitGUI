"""Unit tests for in-app self-updater."""

from __future__ import annotations

import zipfile
from pathlib import Path

from app.core.updater import (
    apply_source_zip_update,
    apply_update,
    check_for_update,
    parse_github_repo,
)


def test_parse_github_repo() -> None:
    assert parse_github_repo("alice/MediaToolkitGUI") == ("alice", "MediaToolkitGUI")
    assert parse_github_repo("https://github.com/alice/MediaToolkitGUI/") == (
        "alice",
        "MediaToolkitGUI",
    )
    assert parse_github_repo("https://github.com/alice/MediaToolkitGUI.git") == (
        "alice",
        "MediaToolkitGUI",
    )
    assert parse_github_repo("https://example.com/releases/app.zip") is None
    assert parse_github_repo("") is None


def test_apply_source_zip_preserves_tools_and_venv(tmp_path: Path) -> None:
    app_root = tmp_path / "installed_app"
    (app_root / "app").mkdir(parents=True)
    (app_root / "tools").mkdir()
    (app_root / ".venv").mkdir()

    (app_root / "main.py").write_text("print('old')\n", encoding="utf-8")
    (app_root / "requirements.txt").write_text("PySide6>=6.7.0\n", encoding="utf-8")
    (app_root / "tools" / "ffmpeg.exe").write_bytes(b"precious-ffmpeg")
    (app_root / ".venv" / "marker.txt").write_text("keep-me", encoding="utf-8")

    # Build a GitHub-style nested zipball containing updated files + a bogus tools/ entry
    zip_path = tmp_path / "update.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("repo-main/main.py", "print('new-v2')\n")
        zf.writestr("repo-main/app/version.py", 'APP_VERSION = "2.0.0"\n')
        zf.writestr("repo-main/requirements.txt", "PySide6>=6.7.0\n")
        zf.writestr("repo-main/tools/ffmpeg.exe", b"SHOULD-NOT-OVERWRITE")

    reqs_changed = apply_source_zip_update(zip_path, app_root)
    assert reqs_changed is False
    assert (app_root / "main.py").read_text(encoding="utf-8") == "print('new-v2')\n"
    assert '2.0.0' in (app_root / "app" / "version.py").read_text(encoding="utf-8")
    # Protected folders must be untouched!
    assert (app_root / "tools" / "ffmpeg.exe").read_bytes() == b"precious-ffmpeg"
    assert (app_root / ".venv" / "marker.txt").read_text(encoding="utf-8") == "keep-me"


def test_local_zip_check_and_apply(tmp_path: Path) -> None:
    app_root = tmp_path / "app_dir"
    app_root.mkdir()
    (app_root / "main.py").write_text("v1", encoding="utf-8")

    zip_path = tmp_path / "MediaToolkitGUI_OneClick.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("MediaToolkitGUI/main.py", "v2")
        zf.writestr("MediaToolkitGUI/app/__init__.py", "")

    check = check_for_update(str(zip_path), frozen=False)
    assert check.update_available is True
    assert check.asset_kind == "zip"

    outcome = apply_update(check, app_root=app_root, frozen=False)
    assert outcome["mode"] == "source"
    assert (app_root / "main.py").read_text(encoding="utf-8") == "v2"
