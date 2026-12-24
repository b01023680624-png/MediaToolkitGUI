"""Batch job queue engine supporting per-job Pause/Resume, cancellation, and concurrency."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from PySide6.QtCore import QObject, Signal

from app.core.commands import format_command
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
    """Represents a single executable CLI job in the batch queue."""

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

    @property
    def command_preview(self) -> str:
        return format_command(self.program, self.args)


class QueueManager(QObject):
    """Manages queued, running, paused, and completed media jobs with configurable concurrency."""

    job_added = Signal(str)
    job_updated = Signal(str)
    job_log_appended = Signal(str, str)  # (job_id, line)
    queue_changed = Signal()

    def __init__(self, max_concurrent: int = 2, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._max_concurrent = max(1, max_concurrent)
        self._jobs: list[MediaJob] = []
        self._job_map: dict[str, MediaJob] = {}
        self._runners: dict[str, ProcessRunner] = {}
        self._pausing_ids: set[str] = set()
        self._paused = False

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

    def add_job(self, job: MediaJob, auto_start: bool = True) -> MediaJob:
        """Append a job to the queue and optionally start it immediately if a slot is free."""
        self._jobs.append(job)
        self._job_map[job.job_id] = job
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
        """Stop starting new queued jobs while allowing currently running jobs to finish."""
        self._paused = True
        self.queue_changed.emit()

    def pause_job(self, job_id: str) -> None:
        """Pause a running or queued job (preserving downloaded temp segments for clean Resume)."""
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
            self.job_updated.emit(job_id)
            self.queue_changed.emit()

    def resume_job(self, job_id: str) -> None:
        """Resume a paused job cleanly from its preserved temp directory."""
        job = self._job_map.get(job_id)
        if not job or job.status != JobStatus.PAUSED:
            return
        job.status = JobStatus.QUEUED
        job.exit_code = None
        job.detail = "Resuming..."
        line = "--- Resuming download from saved progress ---"
        job.logs.append(line)
        self.job_log_appended.emit(job_id, line)
        self.job_updated.emit(job_id)
        self.queue_changed.emit()
        if not self._paused:
            self._schedule()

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
        job.status = JobStatus.QUEUED
        job.progress = 0.0
        job.exit_code = None
        job.detail = "Re-queued"
        job.logs.append("--- Retrying job ---")
        self.job_updated.emit(job_id)
        self.queue_changed.emit()
        if not self._paused:
            self._schedule()

    def remove_job(self, job_id: str) -> bool:
        job = self._job_map.get(job_id)
        if not job or job.status == JobStatus.RUNNING:
            return False
        self._jobs = [j for j in self._jobs if j.job_id != job_id]
        self._job_map.pop(job_id, None)
        self.queue_changed.emit()
        return True

    def clear_finished(self) -> None:
        """Remove completed, failed, and canceled jobs from the list."""
        keep: list[MediaJob] = []
        for job in self._jobs:
            if job.status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.PAUSED):
                keep.append(job)
            else:
                self._job_map.pop(job.job_id, None)
        self._jobs = keep
        self.queue_changed.emit()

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
        runner = ProcessRunner(job.tool_kind, self)
        self._runners[job.job_id] = runner

        is_resume = job.progress > 0 and job.detail == "Resuming..."
        job.status = JobStatus.RUNNING
        if not is_resume:
            job.progress = -1.0 if job.tool_kind == "n_m3u8dl_re" else 0.0
            job.detail = "Starting..."
        header_line = f"$ {job.command_preview}"
        job.logs.append(header_line)
        self.job_log_appended.emit(job.job_id, header_line)
        self.job_updated.emit(job.job_id)
        self.queue_changed.emit()

        runner.output_received.connect(
            lambda line, jid=job.job_id: self._on_output(jid, line)
        )
        runner.progress_updated.connect(
            lambda pct, detail, jid=job.job_id: self._on_progress(jid, pct, detail)
        )
        runner.error_occurred.connect(
            lambda msg, jid=job.job_id: self._on_error(jid, msg)
        )
        runner.finished.connect(
            lambda code, canceled, jid=job.job_id: self._on_finished(jid, code, canceled)
        )

        runner.start(job.program, job.args, working_dir=job.working_dir)

    def _on_output(self, job_id: str, line: str) -> None:
        job = self._job_map.get(job_id)
        if not job:
            return
        job.logs.append(line)
        if len(job.logs) > 5000:
            del job.logs[:1000]
        self.job_log_appended.emit(job_id, line)

    def _on_progress(self, job_id: str, percent: float, detail: str) -> None:
        job = self._job_map.get(job_id)
        if not job:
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
        job.logs.append(err_line)
        job.detail = message
        self.job_log_appended.emit(job_id, err_line)
        self.job_updated.emit(job_id)

    def _on_finished(self, job_id: str, exit_code: int, was_canceled: bool) -> None:
        runner = self._runners.pop(job_id, None)
        if runner is not None:
            runner.deleteLater()

        was_paused = job_id in self._pausing_ids
        self._pausing_ids.discard(job_id)

        job = self._job_map.get(job_id)
        if job:
            job.exit_code = exit_code
            if was_paused:
                job.status = JobStatus.PAUSED
                pct_str = f"{job.progress:.1f}%" if job.progress >= 0 else "starting"
                job.detail = f"Paused at {pct_str} — click Resume to continue"
            elif was_canceled:
                job.status = JobStatus.CANCELED
                job.detail = "Canceled by user"
            elif exit_code == 0:
                job.status = JobStatus.COMPLETED
                job.progress = 100.0
                job.detail = "Completed"
            else:
                job.status = JobStatus.FAILED
                job.detail = f"Failed (exit code {exit_code})"
            summary = f"--- Process finished: {job.detail} ---"
            job.logs.append(summary)
            self.job_log_appended.emit(job_id, summary)
            self.job_updated.emit(job_id)

        self.queue_changed.emit()
        self._schedule()
