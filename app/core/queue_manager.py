"""Persistent batch job queue supporting multi-stage resumable downloads, Pause/Resume, and partial muxing."""

from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from app.core.commands import format_command
from app.core.download_pipeline import (
    DownloadPlan,
    TrackTask,
    build_final_mux_command,
    build_track_download_command,
    cleanup_track_tmp,
    find_completed_track_file,
    remove_incomplete_track_outputs,
    stage_logs_indicate_failure,
)
from app.core.runner import ProcessRunner


class JobStatus(str, Enum):
    QUEUED = "Queued"
    RUNNING = "Running"
    PAUSED = "Paused"
    COMPLETED = "Completed"
    FAILED = "Failed"
    CANCELED = "Canceled"


@dataclass
class MediaJob:
    """Represents a single CLI job or a multi-stage resumable DownloadPlan job."""

    title: str
    tool_kind: str  # "n_m3u8dl_re", "ffmpeg", "mp4decrypt"
    program: str
    args: list[str]
    working_dir: str = ""
    output_hint: str = ""
    job_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    status: JobStatus = JobStatus.QUEUED
    progress: float = 0.0
    detail: str = "Waiting in queue"
    exit_code: int | None = None
    created_at: str = field(default_factory=lambda: datetime.now().strftime("%H:%M:%S"))
    logs: list[str] = field(default_factory=list)
    download_plan: DownloadPlan | None = None
    active_phase: str = ""  # "" | "downloading" | "merging" | "decrypting" | "muxing"
    log_file: str = ""

    @property
    def command_preview(self) -> str:
        return format_command(self.program, self.args)

    @property
    def is_critical_phase(self) -> bool:
        """True while the job is actively decrypting, binary-merging, or muxing."""
        if self.status != JobStatus.RUNNING:
            return False
        if self.tool_kind == "mp4decrypt":
            return True
        return self.active_phase in ("decrypting", "merging", "muxing")

    @property
    def critical_phase_label(self) -> str:
        """Human-friendly label for the active critical phase."""
        if self.tool_kind == "mp4decrypt" or self.active_phase == "decrypting":
            return "Decrypting"
        if self.active_phase == "merging":
            return "Merging"
        if self.active_phase == "muxing":
            return "Muxing"
        return ""

    @property
    def can_mux_partial(self) -> bool:
        """True when a paused/failed multi-track job already has at least 1 saved track on disk."""
        if self.download_plan is None:
            return False
        if self.status not in (JobStatus.PAUSED, JobStatus.FAILED):
            return False
        return len(self.download_plan.completed_tracks()) > 0

    def to_persist_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "title": self.title,
            "tool_kind": self.tool_kind,
            "program": self.program,
            "args": list(self.args),
            "working_dir": self.working_dir,
            "output_hint": self.output_hint,
            "status": self.status.value,
            "progress": self.progress,
            "detail": self.detail,
            "exit_code": self.exit_code,
            "created_at": self.created_at,
            "logs": self.logs[-250:],
            "log_file": self.log_file,
            "download_plan": self.download_plan.to_dict() if self.download_plan else None,
        }

    @classmethod
    def from_persist_dict(cls, data: dict[str, Any]) -> "MediaJob":
        raw_status = str(data.get("status", JobStatus.PAUSED.value))
        try:
            status = JobStatus(raw_status)
        except ValueError:
            status = JobStatus.PAUSED
        # Any job that was actively running when the app closed is restored safely as PAUSED
        if status in (JobStatus.RUNNING, JobStatus.QUEUED):
            status = JobStatus.PAUSED
            detail = "Restored from previous session — click Resume to continue"
        else:
            detail = str(data.get("detail", ""))

        plan_raw = data.get("download_plan")
        plan = DownloadPlan.from_dict(plan_raw) if isinstance(plan_raw, dict) else None
        progress = plan.overall_progress() if plan is not None else float(data.get("progress", 0.0))

        log_file = str(data.get("log_file", ""))
        logs = list(data.get("logs", []))
        if log_file:
            lf = Path(log_file)
            if lf.is_file():
                try:
                    file_lines = lf.read_text(encoding="utf-8", errors="replace").splitlines()
                    if file_lines:
                        logs = file_lines[-4000:]
                except OSError:
                    pass

        return cls(
            job_id=str(data.get("job_id", uuid.uuid4().hex[:8])),
            title=str(data.get("title", "Restored Job")),
            tool_kind=str(data.get("tool_kind", "n_m3u8dl_re")),
            program=str(data.get("program", "")),
            args=list(data.get("args", [])),
            working_dir=str(data.get("working_dir", "")),
            output_hint=str(data.get("output_hint", "")),
            status=status,
            progress=progress,
            detail=detail,
            exit_code=data.get("exit_code"),
            created_at=str(data.get("created_at", "")),
            logs=logs,
            download_plan=plan,
            log_file=log_file,
        )


class QueueManager(QObject):
    """Manages queued, running, paused, and completed jobs with multi-track resume & persistence."""

    job_added = Signal(str)
    job_updated = Signal(str)
    job_log_appended = Signal(str, str)  # (job_id, line)
    queue_changed = Signal()

    def __init__(
        self,
        max_concurrent: int = 2,
        state_path: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._max_concurrent = max(1, max_concurrent)
        self._state_path = Path(state_path) if state_path is not None else None
        self._jobs: list[MediaJob] = []
        self._job_map: dict[str, MediaJob] = {}
        self._runners: dict[str, ProcessRunner] = {}
        self._active_stage: dict[str, tuple[str, str]] = {}  # job_id -> ("track", track_id) | ("mux", final_path)
        self._stage_logs: dict[str, list[str]] = {}
        self._pausing_ids: set[str] = set()
        self._paused = False

        if self._state_path is not None:
            self.load_persisted_jobs()

    @property
    def logs_dir(self) -> Path | None:
        if self._state_path is None:
            return None
        return self._state_path.parent / "logs"

    @property
    def max_concurrent(self) -> int:
        return self._max_concurrent

    def set_max_concurrent(self, value: int) -> None:
        self._max_concurrent = max(1, min(8, value))
        self._schedule()

    @property
    def paused(self) -> bool:
        return self._paused

    def jobs(self) -> list[MediaJob]:
        return list(self._jobs)

    def get_job(self, job_id: str) -> MediaJob | None:
        return self._job_map.get(job_id)

    def active_count(self) -> int:
        return len(self._runners)

    def queued_count(self) -> int:
        return sum(1 for j in self._jobs if j.status == JobStatus.QUEUED)

    def critical_active_jobs(self) -> list[MediaJob]:
        """Return currently running jobs that are actively decrypting, merging, or muxing."""
        return [j for j in self._jobs if j.is_critical_phase]

    def pause_all_for_exit(self) -> None:
        """Pause all running/queued jobs cleanly so saved tracks and segments can be resumed next launch."""
        self._paused = True
        for job in list(self._jobs):
            if job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
                self.pause_job(job.job_id)
        self.save_persisted_jobs()

    def _ensure_job_log_file(self, job: MediaJob) -> Path | None:
        ldir = self.logs_dir
        if ldir is None:
            return None
        try:
            ldir.mkdir(parents=True, exist_ok=True)
            if not job.log_file:
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                job.log_file = str(ldir / f"{stamp}_{job.job_id}.log")
                self._prune_old_logs(ldir, keep=60)
            return Path(job.log_file)
        except OSError:
            return None

    def _prune_old_logs(self, ldir: Path, keep: int = 60) -> None:
        try:
            files = sorted(
                (p for p in ldir.glob("*.log") if p.is_file()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for old in files[keep:]:
                try:
                    old.unlink()
                except OSError:
                    pass
        except OSError:
            pass

    def _append_job_log(self, job: MediaJob, line: str) -> None:
        job.logs.append(line)
        if len(job.logs) > 5000:
            del job.logs[:1000]
        lf = self._ensure_job_log_file(job)
        if lf is not None:
            try:
                with lf.open("a", encoding="utf-8", errors="replace") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass
        self.job_log_appended.emit(job.job_id, line)

    def export_job_report(self, job_id: str) -> str:
        """Build a clean, shareable diagnostic report for a job (metadata + track states + logs)."""
        from app.version import APP_NAME, APP_VERSION

        job = self._job_map.get(job_id)
        if not job:
            return ""

        lines = [
            f"=== {APP_NAME} v{APP_VERSION} — Job Diagnostic Report ===",
            f"Exported: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f"Job:      {job.title} (ID: {job.job_id})",
            f"Tool:     {job.tool_kind}",
            f"Status:   {job.status.value} ({job.progress:.1f}%)",
            f"Detail:   {job.detail}",
        ]
        if job.active_phase:
            lines.append(f"Phase:    {job.active_phase}")
        if job.log_file:
            lines.append(f"Log File: {job.log_file}")
        if job.download_plan is not None:
            lines.append(f"Tracks:   {job.download_plan.track_summary_text()}")
            lines.append(f"Save Dir: {job.download_plan.save_dir}")
        lines.append(f"Command:  {job.command_preview}")
        lines.append("=" * 64)
        lines.extend(job.logs)
        return "\n".join(lines) + "\n"

    def save_persisted_jobs(self) -> None:
        if self._state_path is None:
            return
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            # Persist unfinished jobs + most recent 50 jobs
            payload = [j.to_persist_dict() for j in self._jobs[-50:]]
            with self._state_path.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
        except OSError:
            pass

    def load_persisted_jobs(self) -> None:
        if self._state_path is None or not self._state_path.is_file():
            return
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                return
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                job = MediaJob.from_persist_dict(entry)
                # Keep paused/failed jobs (and recent completed jobs)
                self._jobs.append(job)
                self._job_map[job.job_id] = job
        except (OSError, ValueError, TypeError):
            pass

    def add_job(self, job: MediaJob, auto_start: bool = True) -> MediaJob:
        self._jobs.append(job)
        self._job_map[job.job_id] = job
        self._ensure_job_log_file(job)
        self.save_persisted_jobs()
        self.job_added.emit(job.job_id)
        self.queue_changed.emit()
        if auto_start and not self._paused:
            self._schedule()
        return job

    def start_queue(self) -> None:
        self._paused = False
        self._schedule()
        self.queue_changed.emit()

    def pause_queue(self) -> None:
        self._paused = True
        self.queue_changed.emit()

    def pause_job(self, job_id: str) -> None:
        """Pause a running or queued job (preserving all saved tracks and partial segments)."""
        job = self._job_map.get(job_id)
        if not job:
            return
        if job_id in self._runners:
            self._pausing_ids.add(job_id)
            job.detail = "Pausing..."
            self.job_updated.emit(job_id)
            self._runners[job_id].cancel()
        elif job.status == JobStatus.QUEUED:
            job.status = JobStatus.PAUSED
            job.detail = "Paused"
            self.save_persisted_jobs()
            self.job_updated.emit(job_id)
            self.queue_changed.emit()

    def resume_job(self, job_id: str) -> None:
        """Resume a paused or failed job cleanly—skipping already-saved tracks & finished segments."""
        job = self._job_map.get(job_id)
        if not job or job.status not in (JobStatus.PAUSED, JobStatus.FAILED, JobStatus.CANCELED):
            return
        if job.download_plan is not None:
            for t in job.download_plan.tracks:
                if not t.has_valid_saved_file():
                    t.status = "pending"
                    t.error = ""
            job.download_plan.save_state()

        job.status = JobStatus.QUEUED
        job.exit_code = None
        job.detail = "Resuming..."
        self._append_job_log(job, "--- Resuming job (keeping completed tracks & saved segments) ---")
        self.save_persisted_jobs()
        self.job_updated.emit(job_id)
        self.queue_changed.emit()
        if not self._paused:
            self._schedule()

    def update_job_source_and_resume(
        self, job_id: str, new_source_or_cmd: str, auto_resume: bool = True
    ) -> str:
        """Update expired URL/headers/keys on a paused/failed DownloadPlan job and optionally resume it."""
        job = self._job_map.get(job_id)
        if not job or job.download_plan is None:
            raise ValueError("This job does not have a resumable download plan.")
        if job.status == JobStatus.RUNNING:
            raise ValueError("Pause the job first before updating its stream link.")
        summary = job.download_plan.update_source_from_text(new_source_or_cmd)
        self._append_job_log(job, f"--- Updated stream source ({summary}) while keeping saved files ---")
        if auto_resume:
            self.resume_job(job_id)
        else:
            job.detail = f"Updated stream link ({summary}) — click Resume to continue"
            self.save_persisted_jobs()
            self.job_updated.emit(job_id)
            self.queue_changed.emit()
        return summary

    def update_job_tracks(
        self,
        job_id: str,
        *,
        probed=None,
        selected_video=None,
        selected_audios=None,
        selected_subtitles=None,
        kept_track_ids: set[str] | None = None,
        mux_format: str | None = None,
        save_name: str | None = None,
        auto_resume: bool = False,
    ) -> str:
        """Edit selected tracks (add/remove/switch quality) on a paused/failed/canceled DownloadPlan job."""
        job = self._job_map.get(job_id)
        if not job or job.download_plan is None:
            raise ValueError("This job does not have an editable download plan.")
        if job.status == JobStatus.RUNNING:
            raise ValueError("Pause the job first before editing its tracks.")

        plan = job.download_plan
        if probed is not None:
            summary = plan.apply_stream_selection(
                probed=probed,
                selected_video=selected_video,
                selected_audios=list(selected_audios or []),
                selected_subtitles=list(selected_subtitles or []),
                mux_format=mux_format,
                save_name=save_name,
            )
        elif kept_track_ids is not None:
            summary = plan.apply_kept_track_ids(
                kept_track_ids,
                mux_format=mux_format,
                save_name=save_name,
            )
        else:
            raise ValueError("Provide either stream selections or kept_track_ids.")

        if save_name and save_name.strip():
            job.title = f"Download: {plan.save_name}"
        job.progress = plan.overall_progress()
        job.detail = "Tracks updated — click Resume to continue"
        self._append_job_log(job, f"--- Edited tracks: {summary} ---")
        self.save_persisted_jobs()
        self.job_updated.emit(job_id)
        self.queue_changed.emit()

        if auto_resume:
            self.resume_job(job_id)
        return summary

    def mux_downloaded_so_far(self, job_id: str) -> None:
        """Mux all already-completed tracks of a paused/failed job into the final video file."""
        job = self._job_map.get(job_id)
        if not job or job.download_plan is None:
            raise ValueError("No resumable download plan attached to this job.")
        if job.status == JobStatus.RUNNING:
            raise ValueError("Pause the job before muxing partial tracks.")
        completed = job.download_plan.completed_tracks()
        if not completed:
            raise ValueError("No completed tracks are saved on disk yet.")

        self._append_job_log(job, f"--- Muxing {len(completed)} completed track(s) downloaded so far ---")
        self._launch_mux_stage(job, tracks_to_mux=completed)

    def cancel_job(self, job_id: str) -> None:
        job = self._job_map.get(job_id)
        if not job:
            return
        self._pausing_ids.discard(job_id)
        if job_id in self._runners:
            job.detail = "Canceling..."
            self.job_updated.emit(job_id)
            self._runners[job_id].cancel()
        elif job.status in (JobStatus.QUEUED, JobStatus.PAUSED):
            job.status = JobStatus.CANCELED
            job.detail = "Canceled"
            self.save_persisted_jobs()
            self.job_updated.emit(job_id)
            self.queue_changed.emit()

    def cancel_all(self) -> None:
        self._paused = True
        for job in list(self._jobs):
            if job.status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.PAUSED):
                self.cancel_job(job.job_id)
        self.queue_changed.emit()

    def retry_job(self, job_id: str) -> None:
        job = self._job_map.get(job_id)
        if not job or job.status == JobStatus.RUNNING:
            return
        if job.download_plan is not None:
            # For resumable downloads, Retry is smart Resume (never throws away saved tracks!)
            self.resume_job(job_id)
            return
        job.status = JobStatus.QUEUED
        job.progress = 0.0
        job.exit_code = None
        job.detail = "Re-queued"
        self._append_job_log(job, "--- Retrying job ---")
        self.save_persisted_jobs()
        self.job_updated.emit(job_id)
        self.queue_changed.emit()
        if not self._paused:
            self._schedule()

    def remove_job(self, job_id: str, delete_workspace: bool = False) -> bool:
        job = self._job_map.get(job_id)
        if not job or job.status == JobStatus.RUNNING or job.is_critical_phase:
            return False
        if delete_workspace and job.download_plan is not None:
            ws = Path(job.download_plan.workspace_dir)
            if ws.exists():
                shutil.rmtree(ws, ignore_errors=True)
        self._jobs = [j for j in self._jobs if j.job_id != job_id]
        self._job_map.pop(job_id, None)
        self.save_persisted_jobs()
        self.queue_changed.emit()
        return True

    def clear_finished(self) -> None:
        keep: list[MediaJob] = []
        for job in self._jobs:
            if job.status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.PAUSED, JobStatus.FAILED):
                keep.append(job)
            else:
                self._job_map.pop(job.job_id, None)
        self._jobs = keep
        self.save_persisted_jobs()
        self.queue_changed.emit()

    # ── Scheduling & Multi-Stage Launching ────────────────────────────────────────

    def _schedule(self) -> None:
        if self._paused:
            return
        while len(self._runners) < self._max_concurrent:
            next_job = next(
                (j for j in self._jobs if j.status == JobStatus.QUEUED), None
            )
            if next_job is None:
                break
            self._launch(next_job)

    def _launch(self, job: MediaJob) -> None:
        if job.download_plan is not None:
            self._advance_download_plan(job)
            return
        self._start_single_process(job, job.tool_kind, job.program, job.args, job.working_dir)

    def _advance_download_plan(self, job: MediaJob) -> None:
        plan = job.download_plan
        assert plan is not None
        plan.ensure_dirs()

        next_track = plan.next_incomplete_track()
        if next_track is not None:
            self._launch_track_stage(job, next_track)
            return

        # All tracks are completed on disk!
        if len(plan.tracks) == 1 and plan.tracks[0].kind == "all":
            # Single combined download already wrote its final output directly to save_dir
            plan.final_output_path = plan.tracks[0].saved_file
            plan.mux_status = "completed"
            plan.save_state()
            plan.cleanup_workspace()
            self._mark_job_completed(job, f"Completed -> {Path(plan.final_output_path).name}")
            return

        if plan.mux_enabled:
            self._launch_mux_stage(job)
            return

        # No muxing requested: move individual completed tracks into save_dir
        moved = 0
        for t in plan.completed_tracks():
            src = Path(t.saved_file)
            dest = Path(plan.save_dir) / f"{plan.save_name}_{t.track_id}{src.suffix}"
            shutil.copy2(src, dest)
            moved += 1
        plan.mux_status = "completed"
        plan.save_state()
        plan.cleanup_workspace()
        self._mark_job_completed(job, f"Completed ({moved} track file(s) saved)")

    def _launch_track_stage(self, job: MediaJob, track: TrackTask) -> None:
        plan = job.download_plan
        assert plan is not None
        # Remove any stale/half-decrypted output in tracks/ for this incomplete track,
        # while keeping ALL downloaded segments in tmp/ completely untouched!
        remove_incomplete_track_outputs(plan, track)
        prog, args = build_track_download_command(plan, track)
        job.program = prog
        job.args = args

        track.status = "running"
        track.error = ""
        plan.save_state()

        self._active_stage[job.job_id] = ("track", track.track_id)
        job.active_phase = "downloading"
        done_count = len(plan.completed_tracks())
        total_count = len(plan.tracks)
        step_msg = f"--- Stage [{done_count + 1}/{total_count}]: Downloading {track.label} ---"
        self._append_job_log(job, step_msg)
        job.detail = f"Downloading {track.label}..."
        self._start_single_process(job, "n_m3u8dl_re", prog, args, plan.save_dir)

    def _launch_mux_stage(
        self, job: MediaJob, tracks_to_mux: list[TrackTask] | None = None
    ) -> None:
        plan = job.download_plan
        assert plan is not None
        selected = tracks_to_mux if tracks_to_mux is not None else plan.completed_tracks()

        # If only 1 track exists and its extension already matches mux_format, copy directly or remux cleanly
        prog, args, final_path = build_final_mux_command(plan, tracks_to_mux=selected)
        job.program = prog
        job.args = args
        plan.mux_status = "running"
        plan.save_state()

        self._active_stage[job.job_id] = ("mux", str(final_path))
        job.active_phase = "muxing"
        msg = f"--- Final Stage: Muxing {len(selected)} track(s) -> {final_path.name} ---"
        self._append_job_log(job, msg)
        job.detail = f"Muxing {len(selected)} track(s) with FFmpeg..."
        self._start_single_process(job, "ffmpeg", prog, args, plan.save_dir)

    def _start_single_process(
        self,
        job: MediaJob,
        runner_kind: str,
        program: str,
        args: list[str],
        working_dir: str,
    ) -> None:
        runner = ProcessRunner(runner_kind, self)
        self._runners[job.job_id] = runner
        self._stage_logs[job.job_id] = []

        is_resume = job.progress > 0 and "Resum" in job.detail
        job.status = JobStatus.RUNNING
        if runner_kind == "mp4decrypt":
            job.active_phase = "decrypting"
        if not is_resume and job.download_plan is None:
            job.progress = -1.0 if runner_kind == "n_m3u8dl_re" else 0.0
            job.detail = "Decrypting..." if runner_kind == "mp4decrypt" else "Starting..."
        elif job.download_plan is not None:
            job.progress = job.download_plan.overall_progress()
            if job.progress <= 0:
                job.progress = -1.0

        header_line = f"$ {format_command(program, args)}"
        self._append_job_log(job, header_line)
        self.save_persisted_jobs()
        self.job_updated.emit(job.job_id)
        self.queue_changed.emit()

        runner.output_received.connect(
            lambda line, jid=job.job_id: self._on_output(jid, line)
        )
        runner.progress_updated.connect(
            lambda pct, detail, jid=job.job_id: self._on_progress(jid, pct, detail)
        )
        runner.phase_changed.connect(
            lambda phase, jid=job.job_id: self._on_phase_changed(jid, phase)
        )
        runner.error_occurred.connect(
            lambda msg, jid=job.job_id: self._on_error(jid, msg)
        )
        runner.finished.connect(
            lambda code, canceled, jid=job.job_id: self._on_finished(jid, code, canceled)
        )

        runner.start(program, args, working_dir=working_dir)

    def _on_phase_changed(self, job_id: str, phase: str) -> None:
        job = self._job_map.get(job_id)
        if not job or job.status != JobStatus.RUNNING:
            return
        if phase and phase != job.active_phase:
            job.active_phase = phase
            self.job_updated.emit(job_id)

    def _on_output(self, job_id: str, line: str) -> None:
        job = self._job_map.get(job_id)
        if not job:
            return
        stage_buf = self._stage_logs.get(job_id)
        if stage_buf is not None:
            stage_buf.append(line)
            if len(stage_buf) > 1000:
                del stage_buf[:250]
        self._append_job_log(job, line)

    def _on_progress(self, job_id: str, percent: float, detail: str) -> None:
        job = self._job_map.get(job_id)
        if not job:
            return

        plan = job.download_plan
        stage = self._active_stage.get(job_id)
        if plan is not None and stage is not None:
            stage_kind, stage_ref = stage
            if stage_kind == "track":
                track = next((t for t in plan.tracks if t.track_id == stage_ref), None)
                if track is not None:
                    if percent >= 0:
                        track.progress = percent
                    job.progress = plan.overall_progress()
                    if job.progress <= 0 and percent < 0:
                        job.progress = -1.0
                    job.detail = f"{track.label}: {detail}" if detail else track.label
                    self.job_updated.emit(job_id)
                    return
            elif stage_kind == "mux":
                job.progress = max(plan.overall_progress(), 95.0 if percent < 0 else min(99.0, plan.overall_progress() + percent / (len(plan.tracks) + 1)))
                job.detail = f"Muxing: {detail}" if detail else "Muxing tracks..."
                self.job_updated.emit(job_id)
                return

        if percent >= 0:
            job.progress = percent
        elif job.progress <= 0:
            job.progress = -1.0
        if detail:
            job.detail = detail
        self.job_updated.emit(job_id)

    def _on_error(self, job_id: str, message: str) -> None:
        job = self._job_map.get(job_id)
        if not job or job_id in self._pausing_ids:
            return
        err_line = f"[ERROR] {message}"
        job.detail = message
        self._append_job_log(job, err_line)
        self.job_updated.emit(job_id)

    def _on_finished(self, job_id: str, exit_code: int, was_canceled: bool) -> None:
        runner = self._runners.pop(job_id, None)
        if runner is not None:
            runner.deleteLater()

        was_paused = job_id in self._pausing_ids
        self._pausing_ids.discard(job_id)
        stage = self._active_stage.pop(job_id, None)
        stage_logs = self._stage_logs.pop(job_id, [])

        job = self._job_map.get(job_id)
        if not job:
            self.queue_changed.emit()
            self._schedule()
            return

        job.exit_code = exit_code
        job.active_phase = ""

        # Handle Pause or Cancel first (works identically for single or multi-stage jobs!)
        if was_paused:
            if job.download_plan is not None:
                for t in job.download_plan.tracks:
                    if t.status == "running":
                        t.status = "pending"
                if job.download_plan.mux_status == "running":
                    job.download_plan.mux_status = "pending"
                job.download_plan.save_state()
                job.progress = job.download_plan.overall_progress()
            job.status = JobStatus.PAUSED
            pct_str = f"{job.progress:.1f}%" if job.progress >= 0 else "starting"
            job.detail = f"Paused at {pct_str} — click Resume to continue"
            self._finish_status_log(job)
            self._schedule()
            return

        if was_canceled:
            if job.download_plan is not None:
                for t in job.download_plan.tracks:
                    if t.status == "running":
                        t.status = "pending"
                job.download_plan.save_state()
            job.status = JobStatus.CANCELED
            job.detail = "Canceled by user"
            self._finish_status_log(job)
            self._schedule()
            return

        # Multi-stage DownloadPlan handling
        if job.download_plan is not None and stage is not None:
            self._handle_plan_stage_finished(job, stage, exit_code, stage_logs)
            return

        # Standard single-process job (FFmpeg / mp4decrypt)
        if exit_code == 0:
            self._mark_job_completed(job, "Completed")
        else:
            job.status = JobStatus.FAILED
            job.detail = f"Failed (exit code {exit_code})"
            self._finish_status_log(job)
            self._schedule()

    def _handle_plan_stage_finished(
        self,
        job: MediaJob,
        stage: tuple[str, str],
        exit_code: int,
        stage_logs: list[str] | None = None,
    ) -> None:
        plan = job.download_plan
        assert plan is not None
        stage_kind, stage_ref = stage

        if stage_kind == "track":
            track = next((t for t in plan.tracks if t.track_id == stage_ref), None)
            if track is None:
                self._advance_download_plan(job)
                return

            found_file = find_completed_track_file(plan, track)
            stage_err = stage_logs_indicate_failure(stage_logs or [])

            if exit_code == 0 and found_file is not None and not stage_err:
                track.saved_file = str(found_file)
                track.status = "completed"
                track.progress = 100.0
                track.error = ""
                plan.save_state()

                # ONLY clean up raw segments AFTER merge & decryption succeeded and track is safely saved!
                cleanup_track_tmp(plan, track)

                done_msg = f"--- Saved {track.label} ✓ ({found_file.name}) ---"
                self._append_job_log(job, done_msg)
                job.progress = plan.overall_progress()
                self.save_persisted_jobs()
                self.job_updated.emit(job.job_id)

                # Immediately advance to next track (or final FFmpeg mux)!
                self._advance_download_plan(job)
                return

            # Track failed or left incomplete segments! Preserve saved tracks + partial tmp segments.
            track.status = "failed"
            track.error = stage_err or (
                "No merged output produced (incomplete segments)"
                if found_file is None
                else f"Exited with code {exit_code}"
            )
            plan.save_state()

            saved_count = len(plan.completed_tracks())
            job.status = JobStatus.FAILED
            job.progress = plan.overall_progress()
            if saved_count > 0:
                job.detail = (
                    f"Failed on {track.label} ({saved_count} completed track(s) safely saved — "
                    "click Resume, Update Link, or Mux Downloaded)"
                )
            else:
                job.detail = (
                    f"Failed on {track.label} (downloaded segments saved — click Resume or Update Link)"
                )
            self._finish_status_log(job)
            self._schedule()
            return

        # Mux stage finished
        final_path = Path(stage_ref)
        if exit_code == 0 and final_path.is_file() and final_path.stat().st_size > 0:
            plan.mux_status = "completed"
            plan.final_output_path = str(final_path)
            plan.save_state()
            plan.cleanup_workspace()
            self._mark_job_completed(job, f"Completed -> {final_path.name}")
            return

        plan.mux_status = "failed"
        plan.save_state()
        job.status = JobStatus.FAILED
        job.detail = f"FFmpeg mux failed (exit code {exit_code}) — all downloaded tracks are still saved"
        self._finish_status_log(job)
        self._schedule()

    def _mark_job_completed(self, job: MediaJob, detail: str) -> None:
        job.status = JobStatus.COMPLETED
        job.active_phase = ""
        job.progress = 100.0
        job.detail = detail
        self._finish_status_log(job)
        self._schedule()

    def _finish_status_log(self, job: MediaJob) -> None:
        summary = f"--- Process finished: {job.detail} ---"
        self._append_job_log(job, summary)
        self.save_persisted_jobs()
        self.job_updated.emit(job.job_id)
        self.queue_changed.emit()
