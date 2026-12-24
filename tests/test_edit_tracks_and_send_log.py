"""Tests for Edit Tracks (preserving saved tracks, removing/adding streams) and Send Log (redaction, compact mode, dialog)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.core.commands import DownloaderOptions
from app.core.download_pipeline import DownloadPlan, create_download_plan
from app.core.log_sharing import (
    build_github_issue_url,
    build_shareable_log,
    redact_sensitive_log_text,
)
from app.core.queue_manager import JobStatus, MediaJob, QueueManager
from app.core.streams import parse_meta_json
from app.ui.edit_tracks_dialog import EditTracksDialog
from app.ui.send_log_dialog import SendLogDialog


def test_edit_tracks_preserves_saved_video_and_removes_unwanted_audio(
    qapp: QApplication, tmp_path: Path
) -> None:
    probed = parse_meta_json(
        [
            {"MediaType": None, "Resolution": "1920x1080", "Bandwidth": 5361000, "Codecs": "avc1.640028"},
            {"MediaType": None, "Resolution": "1280x720", "Bandwidth": 2179000, "Codecs": "avc1.640020"},
            {"MediaType": "AUDIO", "GroupId": "audio-high", "Language": "en", "Name": "Original"},
            {"MediaType": "AUDIO", "GroupId": "audio-low", "Language": "en", "Name": "Original"},
            {"MediaType": "SUBTITLES", "GroupId": "subs", "Language": "en-GB", "Name": "British English"},
        ]
    )
    plan = create_download_plan(
        options=DownloaderOptions(
            input_source="https://cdn.example.com/master.m3u8",
            save_dir=str(tmp_path / "out"),
            save_name="concert",
        ),
        n_m3u8dl_path="N_m3u8DL-RE",
        ffmpeg_path="ffmpeg",
        mp4decrypt_path="",
        probed=probed,
        selected_video=probed.videos[0],
        selected_audios=[probed.audios[0], probed.audios[1]],  # Mistakenly selected BOTH audios
        selected_subtitles=[],
    )

    # Confirm disambiguated labels distinguish audio-high vs audio-low!
    labels = [t.label for t in plan.tracks]
    assert any("audio-high" in lbl for lbl in labels)
    assert any("audio-low" in lbl for lbl in labels)

    # Simulate Video already completed & saved on disk, and audio-low having leftover tmp segments
    saved_vid = plan.tracks_dir / "track_video.mp4"
    saved_vid.write_bytes(b"real-video-bytes")
    plan.tracks[0].saved_file = str(saved_vid)
    plan.tracks[0].status = "completed"
    plan.tracks[0].progress = 100.0

    unwanted_audio = next(t for t in plan.tracks if "audio-low" in t.label)
    unwanted_tmp = plan.tmp_dir / unwanted_audio.tmp_save_name / "0_aud"
    unwanted_tmp.mkdir(parents=True)
    (unwanted_tmp / "0.m4s").write_bytes(b"junk")
    plan.save_state()

    # Roundtrip persistence keeps available_streams
    reloaded = DownloadPlan.from_dict(plan.to_dict())
    assert reloaded.get_probed_streams() is not None
    assert len(reloaded.get_probed_streams().videos) == 2  # type: ignore[union-attr]

    # Edit tracks via QueueManager: keep 1080p video + audio-high, drop audio-low, add British English sub!
    qm = QueueManager(max_concurrent=1, state_path=tmp_path / "jobs.json")
    qm.pause_queue()
    job = MediaJob(
        job_id=plan.job_id,
        title="Download: concert",
        tool_kind="n_m3u8dl_re",
        program="N_m3u8DL-RE",
        args=[],
        status=JobStatus.PAUSED,
        download_plan=plan,
    )
    qm.add_job(job, auto_start=False)

    aud_high = next(a for a in probed.audios if a.group_id == "audio-high")
    summary = qm.update_job_tracks(
        job.job_id,
        probed=probed,
        selected_video=probed.videos[0],
        selected_audios=[aud_high],
        selected_subtitles=[probed.subtitles[0]],
        mux_format="mkv",
        save_name="concert_fixed",
        auto_resume=False,
    )

    assert "✓ Video (1920x1080)" in summary
    assert "audio-low" not in summary
    assert "British English" in summary
    assert plan.tracks[0].has_valid_saved_file() is True  # Saved video preserved!
    assert not (plan.tmp_dir / unwanted_audio.tmp_save_name).exists()  # Removed audio tmp cleaned!
    assert plan.mux_format == "mkv"
    assert plan.save_name == "concert_fixed"
    assert job.title == "Download: concert_fixed"


def test_edit_tracks_dialog_ui_selection(qapp: QApplication, tmp_path: Path) -> None:
    probed = parse_meta_json(
        [
            {"MediaType": None, "Resolution": "1920x1080", "Bandwidth": 5000000},
            {"MediaType": None, "Resolution": "1280x720", "Bandwidth": 2000000},
            {"MediaType": "AUDIO", "GroupId": "a1", "Language": "en", "Name": "English"},
            {"MediaType": "AUDIO", "GroupId": "a2", "Language": "es", "Name": "Spanish"},
        ]
    )
    plan = create_download_plan(
        options=DownloaderOptions(input_source="https://example.com/m.m3u8", save_dir=str(tmp_path), save_name="film"),
        n_m3u8dl_path="N_m3u8DL-RE",
        ffmpeg_path="ffmpeg",
        mp4decrypt_path="",
        probed=probed,
        selected_video=probed.videos[0],
        selected_audios=probed.audios,
        selected_subtitles=[],
    )
    saved_vid = plan.tracks_dir / "track_video.mp4"
    saved_vid.write_bytes(b"video")
    plan.tracks[0].saved_file = str(saved_vid)
    plan.tracks[0].status = "completed"

    job = MediaJob(
        job_id=plan.job_id,
        title="Download: film",
        tool_kind="n_m3u8dl_re",
        program="N_m3u8DL-RE",
        args=[],
        status=JobStatus.PAUSED,
        download_plan=plan,
    )

    dlg = EditTracksDialog(job)
    assert dlg.mode_stack.currentIndex() == 0
    assert "✓ Saved" in dlg.video_list.item(0).text()
    assert dlg.audio_list.count() == 2

    # Uncheck the second audio track (Spanish)
    dlg.audio_list.item(1).setCheckState(Qt.CheckState.Unchecked)
    dlg._on_save(resume=True)

    assert dlg.result_mode == "probed"
    assert dlg.resume_after_save is True
    assert len(dlg.selected_audios) == 1
    assert dlg.selected_audios[0].group_id == "a1"
    dlg.close()


def test_log_redaction_compact_builder_and_send_log_dialog(
    qapp: QApplication,
) -> None:
    raw = (
        '$ N_m3u8DL-RE.exe "https://cdn.example.com/exp=1798130230~hmac=secret123/playlist.m3u8?pathsig=abc999&token=xyz" '
        '-H "Authorization: Bearer supersecret" -H "Cookie: sid=mycookie" '
        '--key ff80665a96468f065533445e427179d4:f0d65e7689104d578fc72301fa15ea8e'
    )
    redacted = redact_sensitive_log_text(raw)
    assert "supersecret" not in redacted
    assert "mycookie" not in redacted
    assert "f0d65e7689104d578fc72301fa15ea8e" not in redacted
    assert "secret123" not in redacted
    assert "abc999" not in redacted
    assert "cdn.example.com" in redacted
    assert "<REDACTED" in redacted

    job = MediaJob(
        title="Download: SecretShow",
        tool_kind="n_m3u8dl_re",
        program="N_m3u8DL-RE",
        args=[
            "https://cdn.example.com/playlist.m3u8?token=verysecret",
            "--key",
            "ff80665a96468f065533445e427179d4:f0d65e7689104d578fc72301fa15ea8e",
        ],
        status=JobStatus.FAILED,
        logs=[
            raw,
            "Vid 1920x1080 ------------------------------ 1/100 1.00% 2.0MBps",
            "Vid 1920x1080 ------------------------------ 2/100 2.00% 2.0MBps",
            "Vid 1920x1080 ------------------------------ 3/100 3.00% 2.0MBps",
            "09:51:59.060 ERROR: Segment count check not pass",
        ],
    )

    compact_redacted = build_shareable_log(job, compact=True, redact=True)
    assert "f0d65e7689104d578fc72301fa15ea8e" not in compact_redacted
    assert "1/100" not in compact_redacted  # Intermediate noisy ticks compacted
    assert "3/100" in compact_redacted  # Latest progress before error kept
    assert "Segment count check not pass" in compact_redacted

    issue_url = build_github_issue_url("b01023680624-png/MediaToolkitGUI", "Log test", compact_redacted)
    assert issue_url.startswith("https://github.com/b01023680624-png/MediaToolkitGUI/issues/new?")

    dlg = SendLogDialog(job, github_repo="b01023680624-png/MediaToolkitGUI")
    assert "f0d65e7689104d578fc72301fa15ea8e" not in dlg.preview_edit.toPlainText()
    dlg._copy_for_chat()
    assert "Segment count check not pass" in QApplication.clipboard().text()
    dlg.close()


def test_sanitize_filename_prevents_windows_ntfs_ads_zero_kb(tmp_path: Path) -> None:
    from app.core.commands import sanitize_filename
    from app.core.download_pipeline import build_final_mux_command
    from app.core.parser import parse_pasted_command

    assert sanitize_filename("Othello (2022): Full Play") == "Othello (2022) - Full Play"
    assert sanitize_filename('Bad<>:"/\\|?*Name...') == "Bad_ - _Name"
    assert sanitize_filename("CON") == "CON_"

    parsed = parse_pasted_command(
        'N_m3u8DL-RE "https://example.com/p.mpd" --save-name "Othello (2022): Full Play"'
    )
    assert parsed.save_name == "Othello (2022) - Full Play"
    assert ":" not in parsed.save_name

    plan = create_download_plan(
        options=DownloaderOptions(
            input_source="https://example.com/p.mpd",
            save_dir=str(tmp_path),
            save_name="Othello (2022): Full Play",
            mux_format="mkv",
        ),
        n_m3u8dl_path="N_m3u8DL-RE",
        ffmpeg_path="ffmpeg",
        mp4decrypt_path="",
    )
    assert plan.save_name == "Othello (2022) - Full Play"
    fake = plan.tracks_dir / "track_video.mp4"
    fake.parent.mkdir(parents=True, exist_ok=True)
    fake.write_bytes(b"vid")
    plan.tracks[0].saved_file = str(fake)
    plan.tracks[0].status = "completed"
    _ff, _args, final_path = build_final_mux_command(plan)
    assert ":" not in final_path.name
    assert final_path.name == "Othello (2022) - Full Play.mkv"


def test_main_window_send_log_button_opens_dialog(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    from app.core.config import ConfigManager
    from app.ui.main_window import MainWindow

    cfg = ConfigManager(tmp_path / "config.json")
    win = MainWindow(config_manager=cfg, probe_tools_on_start=False)
    win.queue_manager.pause_queue()

    job = MediaJob(
        title="Download: Test",
        tool_kind="n_m3u8dl_re",
        program="N_m3u8DL-RE",
        args=["https://example.com/a.m3u8"],
        status=JobStatus.COMPLETED,
    )
    win.queue_manager.add_job(job, auto_start=False)

    opened_repos: list[str] = []
    monkeypatch.setattr(
        SendLogDialog,
        "exec",
        lambda self: (opened_repos.append(self.github_repo), 0)[1],
    )

    win.queue_tab.send_log_btn.click()
    assert opened_repos == [cfg.config.update_source]
    win.close()

