"""Asynchronous QProcess runner for executing external CLI tools without freezing the UI."""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QProcess, Signal

from app.core.progress import ProgressParser, is_progress_bar_line, split_cli_frames


class ProcessRunner(QObject):
    """Wraps a single QProcess instance with real-time chunk & line streaming."""

    output_received = Signal(str)
    progress_updated = Signal(float, str)  # (percent or -1 if indeterminate, detail)
    phase_changed = Signal(str)  # "" | "downloading" | "merging" | "decrypting" | "muxing"
    finished = Signal(int, bool)  # (exit_code, was_canceled)
    error_occurred = Signal(str)

    def __init__(self, tool_kind: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.tool_kind = tool_kind
        self.parser = ProgressParser(tool_kind)
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._buffer = ""
        self._canceled = False
        self._last_progress: tuple[float, str] | None = None
        self._last_emitted_frame: str = ""
        self._last_phase: str = ""
        self._last_prog_log_time: float = 0.0
        self._last_prog_log_pct: float = -10.0

        self._process.readyReadStandardOutput.connect(self._on_ready_read)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)

    def start(self, program: str, args: list[str], working_dir: str = "") -> None:
        """Launch the process asynchronously."""
        self._canceled = False
        self._buffer = ""
        self._last_progress = None
        self._last_emitted_frame = ""
        self._last_phase = ""
        self._last_prog_log_time = 0.0
        self._last_prog_log_pct = -10.0
        if working_dir:
            self._process.setWorkingDirectory(working_dir)
        self._process.start(program, args)

    def cancel(self) -> None:
        """Terminate the running process gracefully, falling back to kill."""
        if self._process.state() == QProcess.ProcessState.NotRunning:
            return
        self._canceled = True
        self._process.terminate()
        if not self._process.waitForFinished(1500):
            self._process.kill()

    def is_running(self) -> bool:
        return self._process.state() != QProcess.ProcessState.NotRunning

    def _emit_progress(self, pct: float, detail: str, phase: str = "") -> None:
        if phase and phase != self._last_phase:
            self._last_phase = phase
            self.phase_changed.emit(phase)
        key = (round(pct, 1), detail)
        if key == self._last_progress:
            return
        self._last_progress = key
        self.progress_updated.emit(pct, detail)

    def _on_ready_read(self) -> None:
        raw_bytes = bytes(self._process.readAllStandardOutput())
        chunk = raw_bytes.decode("utf-8", errors="replace")
        if not chunk:
            return

        # N_m3u8DL-RE writes live Spectre.Console progress updates WITHOUT \n or \r when piped.
        # Parse progress directly from every incoming chunk immediately so progress bars move live!
        if self.tool_kind == "n_m3u8dl_re":
            frames = split_cli_frames(self._buffer + chunk)
            self._buffer = ""
            for frame in frames:
                self._emit_frame(frame)
            return

        chunk = chunk.replace("\r\n", "\n").replace("\r", "\n")
        self._buffer += chunk

        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            for frame in split_cli_frames(line):
                self._emit_frame(frame)

        # Even without a trailing newline (e.g. mp4decrypt dots), check progress on pending buffer
        if self._buffer.strip():
            update = self.parser.feed(self._buffer)
            if update is not None:
                pct = update.percent if update.percent is not None else -1.0
                self._emit_progress(pct, update.detail, update.phase)

    def _emit_frame(self, cleaned: str) -> None:
        if not cleaned:
            return
        update = self.parser.feed(cleaned)
        if update is not None:
            pct = update.percent if update.percent is not None else -1.0
            self._emit_progress(pct, update.detail, update.phase)

        # Keep logs readable & compact: never drop INFO/WARN/ERROR/command lines,
        # but throttle repetitive progress-bar tick spam to every ~2s or >=2% jump!
        if cleaned == self._last_emitted_frame:
            return
        if is_progress_bar_line(cleaned):
            now = time.monotonic()
            pct_now = update.percent if (update and update.percent is not None) else self._last_prog_log_pct
            jumped = abs(pct_now - self._last_prog_log_pct) >= 2.0 or pct_now >= 100.0
            if not jumped and (now - self._last_prog_log_time) < 2.0:
                return
            self._last_prog_log_time = now
            self._last_prog_log_pct = pct_now

        self._last_emitted_frame = cleaned
        self.output_received.emit(cleaned)

    def _on_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        if self._buffer.strip():
            for frame in split_cli_frames(self._buffer):
                self._emit_frame(frame)
            self._buffer = ""
        self.finished.emit(exit_code, self._canceled)

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if self._canceled:
            return
        if error == QProcess.ProcessError.FailedToStart:
            self.error_occurred.emit(
                f"Failed to start '{self._process.program()}'. Check that the binary path is valid and executable."
            )
            self.finished.emit(-1, False)
        else:
            self.error_occurred.emit(self._process.errorString())
