"""Tests for track-aware resumable DownloadPlan, persistence across restarts, and partial-failure resume."""

from __future__ import annotations

import http.server
import subprocess
import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from app.core.commands import DownloaderOptions
from app.core.download_pipeline import create_download_plan
from app.core.queue_manager import JobStatus, MediaJob, QueueManager
from app.core.streams import parse_meta_json


def test_plan_persistence_and_update_link_preserves_saved_tracks(
    qapp: QApplication, tmp_path: Path
) -> None:
    out_dir = tmp_path / "out"
    state_file = tmp_path / "jobs_state.json"
    probed = parse_meta_json(
        [
            {"MediaType": None, "Resolution": "1920x1080", "Bandwidth": 5000000},
            {"MediaType": "AUDIO", "GroupId": "a1", "Language": "en", "Name": "English"},
            {"MediaType": "SUBTITLES", "GroupId": "s1", "Language": "ar", "Name": "Arabic"},
        ]
    )
    plan = create_download_plan(
        options=DownloaderOptions(
            input_source="https://old.example.com/master.m3u8?token=expired",
            save_dir=str(out_dir),
            save_name="movie",
        ),
        n_m3u8dl_path="N_m3u8DL-RE",
        ffmpeg_path="ffmpeg",
        mp4decrypt_path="",
        probed=probed,
        selected_video=probed.videos[0],
        selected_audios=[probed.audios[0]],
        selected_subtitles=[probed.subtitles[0]],
    )

    # Simulate Video track already saved on disk and Audio track failed
    fake_vid = plan.tracks_dir / "track_video.mp4"
    fake_vid.write_bytes(b"fake-video-data")
    plan.tracks[0].saved_file = str(fake_vid)
    plan.tracks[0].status = "completed"
    plan.tracks[0].progress = 100.0
    plan.tracks[1].status = "failed"
    plan.save_state()

    qm1 = QueueManager(max_concurrent=1, state_path=state_file)
    qm1.pause_queue()
    job = MediaJob(
        job_id=plan.job_id,
        title="Download: movie",
        tool_kind="n_m3u8dl_re",
        program="N_m3u8DL-RE",
        args=[],
        working_dir=str(out_dir),
        output_hint=str(out_dir),
        status=JobStatus.FAILED,
        download_plan=plan,
    )
    qm1.add_job(job, auto_start=False)
    assert job.can_mux_partial is True

    # Simulate app restart: new QueueManager loads from jobs_state.json
    qm2 = QueueManager(max_concurrent=1, state_path=state_file)
    restored = qm2.get_job(plan.job_id)
    assert restored is not None
    assert restored.status == JobStatus.FAILED
    assert restored.download_plan is not None
    assert restored.download_plan.tracks[0].has_valid_saved_file() is True
    assert restored.download_plan.next_incomplete_track().track_id == "audio_0"  # type: ignore[union-attr]
    assert "✓ Video (1920x1080)" in restored.download_plan.track_summary_text()

    # Update expired link with a fresh pasted command -> video stays completed, audio resets to pending!
    qm2.pause_queue()
    summary = qm2.update_job_source_and_resume(
        plan.job_id,
        'N_m3u8DL-RE "https://fresh.example.com/master.m3u8?token=new" -H "Origin: https://fresh.example.com"',
    )
    assert "URL" in summary
    assert restored.download_plan.options.input_source == "https://fresh.example.com/master.m3u8?token=new"
    assert "Origin: https://fresh.example.com" in restored.download_plan.options.headers
    assert restored.download_plan.tracks[0].has_valid_saved_file() is True
    assert restored.download_plan.tracks[1].status == "pending"


def test_real_partial_failure_never_redownloads_finished_video(
    qapp: QApplication, tmp_path: Path
) -> None:
    """End-to-end test using real N_m3u8DL-RE & FFmpeg (skipped on CI where tools/ isn't bundled)."""
    root = Path(__file__).resolve().parents[1]
    re_bin = root / "tools" / "N_m3u8DL-RE"
    ff_bin = root / "tools" / "ffmpeg"
    if not (re_bin.is_file() and ff_bin.is_file()):
        pytest.skip("Local N_m3u8DL-RE / ffmpeg binaries not present in tools/")

    srv = tmp_path / "web"
    out = tmp_path / "out"
    srv.mkdir()
    out.mkdir()

    subprocess.run(
        [
            str(ff_bin), "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
            "-c:v", "libx264", "-f", "mpegts", str(srv / "vid.ts"),
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            str(ff_bin), "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-t", "1", "-c:a", "aac", "-f", "mpegts", str(srv / "aud.ts"),
        ],
        check=True,
        capture_output=True,
    )

    (srv / "master.m3u8").write_text(
        '#EXTM3U\n#EXT-X-VERSION:4\n'
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="English",LANGUAGE="en",DEFAULT=YES,URI="audio.m3u8"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=64x64,AUDIO="aud"\n'
        'video.m3u8\n',
        encoding="utf-8",
    )
    (srv / "video.m3u8").write_text(
        "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:1\n"
        + "".join(f"#EXTINF:1.0,\nvid.ts?i={i}\n" for i in range(3))
        + "#EXT-X-ENDLIST\n",
        encoding="utf-8",
    )
    (srv / "audio.m3u8").write_text(
        "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:1\n"
        + "".join(f"#EXTINF:1.0,\naud.ts?i={i}\n" for i in range(3))
        + "#EXT-X-ENDLIST\n",
        encoding="utf-8",
    )

    fail_audio = [True]
    hits: list[str] = []

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(srv), **kw)

        def do_GET(self):
            hits.append(self.path)
            if fail_audio[0] and "aud.ts?i=1" in self.path:
                self.send_response(500)
                self.end_headers()
                return
            return super().do_GET()

        def log_message(self, *a):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    try:
        probed = parse_meta_json(
            [
                {"MediaType": None, "Resolution": "64x64", "Bandwidth": 2000000},
                {"MediaType": "AUDIO", "GroupId": "aud", "Language": "en", "Name": "English"},
            ]
        )
        plan = create_download_plan(
            options=DownloaderOptions(
                input_source=f"http://127.0.0.1:{port}/master.m3u8",
                save_dir=str(out),
                save_name="resumed_movie",
                thread_count=1,
                retry_count=0,
                mux_enabled=True,
                mux_format="mp4",
            ),
            n_m3u8dl_path=str(re_bin),
            ffmpeg_path=str(ff_bin),
            mp4decrypt_path="",
            probed=probed,
            selected_video=probed.videos[0],
            selected_audios=[probed.audios[0]],
            selected_subtitles=[],
        )

        qm = QueueManager(max_concurrent=1, state_path=tmp_path / "jobs.json")
        job = MediaJob(
            job_id=plan.job_id,
            title="Download: resumed_movie",
            tool_kind="n_m3u8dl_re",
            program=str(re_bin),
            args=[],
            working_dir=str(out),
            output_hint=str(out),
            download_plan=plan,
        )

        def wait_until_terminal() -> None:
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            timer.start(25000)

            def on_upd(_jid: str) -> None:
                if job.status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELED):
                    loop.quit()

            qm.job_updated.connect(on_upd)
            if job.status not in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELED):
                loop.exec()
            timer.stop()
            qm.job_updated.disconnect(on_upd)
            qapp.processEvents()

        # Run 1: Video completes & saves, Audio seg 1 returns 500 -> Job fails cleanly
        qm.add_job(job, auto_start=True)
        wait_until_terminal()

        assert job.status == JobStatus.FAILED
        assert plan.tracks[0].has_valid_saved_file() is True  # Video saved!
        assert plan.tracks[1].status == "failed"  # Audio failed!
        assert job.can_mux_partial is True

        # Run 2: Fix server and Resume -> MUST NOT re-download a single video segment!
        hits.clear()
        fail_audio[0] = False
        qm.resume_job(job.job_id)
        wait_until_terminal()

        assert job.status == JobStatus.COMPLETED
        assert not any("vid.ts" in h for h in hits), f"Video was re-downloaded! hits={hits}"
        assert any("aud.ts?i=1" in h for h in hits)
        assert not any("aud.ts?i=0" in h for h in hits), f"Completed audio seg 0 re-downloaded! hits={hits}"
        assert (out / "resumed_movie.mp4").is_file()
        assert (out / "resumed_movie.mp4").stat().st_size > 0
        # Temp workspace automatically cleaned up after final mux succeeded!
        assert not Path(plan.workspace_dir).exists()
    finally:
        httpd.shutdown()


def test_track_command_preserves_segments_during_decrypt_and_detects_stage_errors(
    tmp_path: Path,
) -> None:
    from app.core.download_pipeline import (
        build_track_download_command,
        cleanup_track_tmp,
        remove_incomplete_track_outputs,
        stage_logs_indicate_failure,
    )

    probed = parse_meta_json(
        [
            {"MediaType": None, "Resolution": "1920x1080", "Bandwidth": 5000000},
            {"MediaType": "AUDIO", "GroupId": "a1", "Language": "en", "Name": "English"},
        ]
    )
    plan = create_download_plan(
        options=DownloaderOptions(
            input_source="https://example.com/master.m3u8",
            save_dir=str(tmp_path / "out"),
            save_name="movie",
        ),
        n_m3u8dl_path="N_m3u8DL-RE",
        ffmpeg_path="ffmpeg",
        mp4decrypt_path="mp4decrypt",
        probed=probed,
        selected_video=probed.videos[0],
        selected_audios=[probed.audios[0]],
        selected_subtitles=[],
    )

    _prog, args = build_track_download_command(plan, plan.tracks[0])
    idx = args.index("--del-after-done")
    assert args[idx + 1] == "false"

    # Simulate partial encrypted output in tracks/ + saved raw segments in tmp/
    seg_dir = plan.tmp_dir / plan.tracks[0].tmp_save_name / "0_vid"
    seg_dir.mkdir(parents=True)
    seg_file = seg_dir / "0001.m4s"
    seg_file.write_bytes(b"segment")
    stale_out = plan.tracks_dir / f"{plan.tracks[0].tmp_save_name}.mp4"
    stale_out.write_bytes(b"half-decrypted")

    # Removing stale output before retry must NEVER delete raw segments in tmp/
    remove_incomplete_track_outputs(plan, plan.tracks[0])
    assert not stale_out.exists()
    assert seg_file.is_file()

    # Post-completion cleanup removes only that track's raw segment folder
    cleanup_track_tmp(plan, plan.tracks[0])
    assert not (plan.tmp_dir / plan.tracks[0].tmp_save_name).exists()

    assert stage_logs_indicate_failure(["10:00:00.000 ERROR: Segment count check not pass, total: 10, downloaded: 8."])
    assert stage_logs_indicate_failure(["10:00:00.000 ERROR: Failed"])
    assert stage_logs_indicate_failure(["10:00:00.000 INFO : Done"]) == ""
    # Real Vimeo/HLS case: inline 'data:' EXT-X-KEY triggers a non-fatal 'ignore.' notice
    # while N_m3u8DL-RE still merges & decrypts 100% cleanly via --key + mp4decrypt.
    assert (
        stage_logs_indicate_failure(
            [
                "13:00:53.234 ERROR: Failed to get KEY, ignore.: One or more errors occurred. (The 'data' scheme is not supported.)",
                "13:00:53.251 WARN : An unrecognized encryption method is detected, binary merging is automatically enabled",
                "13:00:53.313 INFO : Binary merging...",
                "13:00:53.541 INFO : Decrypting using MP4DECRYPT...",
                "13:00:55.736 INFO : Done",
            ]
        )
        == ""
    )
    # Real decryption error AFTER an ignored key notice must still be caught!
    assert stage_logs_indicate_failure(
        [
            "13:00:53.234 ERROR: Failed to get KEY, ignore.: One or more errors occurred. (The 'data' scheme is not supported.)",
            "13:00:55.700 ERROR: Decryption failed",
        ]
    )

