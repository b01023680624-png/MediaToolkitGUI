"""Interactive Edit Tracks dialog for modifying Video, Audio, and Subtitle selections on an existing download job."""

from __future__ import annotations

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.core.queue_manager import MediaJob
from app.core.streams import (
    StreamProbeResult,
    StreamTrack,
    probe_streams,
)
from app.ui.stream_picker import StreamPickerWidget


class _ReloadStreamsWorker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, binary: str, options, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._binary = binary
        self._options = options

    def run(self) -> None:
        try:
            res = probe_streams(self._binary, self._options)
            self.succeeded.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class EditTracksDialog(QDialog):
    """Lets the user add, remove, or change Video/Audio/Subtitle tracks on a paused/failed job."""

    def __init__(self, job: MediaJob, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        assert job.download_plan is not None
        self.job = job
        self.plan = job.download_plan
        self._probed: StreamProbeResult | None = self.plan.get_probed_streams()
        self._probe_worker: _ReloadStreamsWorker | None = None

        # Result payload populated on accept()
        self.result_mode: str = "kept_ids"  # "probed" | "kept_ids"
        self.selected_video: StreamTrack | None = None
        self.selected_audios: list[StreamTrack] = []
        self.selected_subtitles: list[StreamTrack] = []
        self.kept_track_ids: set[str] = set()
        self.chosen_mux_format: str = self.plan.mux_format
        self.chosen_save_name: str = self.plan.save_name
        self.resume_after_save: bool = False

        self.setWindowTitle(f"Edit Tracks — {job.title}")
        self.resize(920, 620)
        self._build_ui()

        if self._probed is not None:
            self._populate_picker(self._probed)
            self.mode_stack.setCurrentIndex(0)
        else:
            self._populate_fallback_list()
            self.mode_stack.setCurrentIndex(1)

    @property
    def probed_result(self) -> StreamProbeResult | None:
        return self._probed

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        title = QLabel("Edit Selected Tracks")
        title.setObjectName("PageTitle")
        sub = QLabel(
            "Uncheck unwanted audio/subtitle tracks, add missed ones, or switch video quality. "
            "Tracks marked '✓ Saved' are already on disk and will NOT be re-downloaded if kept."
        )
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(sub)

        # Output Name + Format + Reload Streams row
        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)

        self.save_name_edit = QLineEdit(self.plan.save_name)
        self.save_name_edit.setPlaceholderText("Output filename (without extension)")

        self.mux_fmt_combo = QComboBox()
        self.mux_fmt_combo.addItems(["mp4", "mkv"])
        idx = self.mux_fmt_combo.findText(self.plan.mux_format.lower())
        if idx >= 0:
            self.mux_fmt_combo.setCurrentIndex(idx)

        self.reload_btn = QPushButton("Reload Stream Options")
        self.reload_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reload_btn.clicked.connect(self._reload_streams)

        meta_row.addWidget(QLabel("File Name:"))
        meta_row.addWidget(self.save_name_edit, 1)
        meta_row.addWidget(QLabel("Format:"))
        meta_row.addWidget(self.mux_fmt_combo)
        meta_row.addWidget(self.reload_btn)
        root.addLayout(meta_row)

        # Inline status banner
        self.status_banner = QFrame()
        self.status_banner.setObjectName("InfoBanner")
        sb_l = QHBoxLayout(self.status_banner)
        sb_l.setContentsMargins(12, 8, 12, 8)
        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("InfoText")
        self.status_lbl.setWordWrap(True)
        sb_l.addWidget(self.status_lbl, 1)
        self.status_banner.setVisible(False)
        root.addWidget(self.status_banner)

        # Mode Stack: 0 = Full-Width Tabbed Stream Picker, 1 = Current Plan Tracks Checklist
        self.mode_stack = QStackedWidget()

        # Page 0: Full-Width Tabbed Video / Audio / Subtitle Picker
        self.stream_picker = StreamPickerWidget(compact_height=False)
        self.video_list = self.stream_picker.video_list
        self.audio_list = self.stream_picker.audio_list
        self.sub_list = self.stream_picker.sub_list
        self.mode_stack.addWidget(self.stream_picker)

        # Page 1: Fallback simple track checklist (for older jobs without stored probe data)
        page_fb = QWidget()
        fb_l = QVBoxLayout(page_fb)
        fb_l.setContentsMargins(0, 0, 0, 0)
        fb_l.setSpacing(8)
        fb_hint = QLabel(
            "Uncheck any track below to drop it from this job, or click 'Reload Stream Options' above to pick from all available qualities, audios, and subtitles."
        )
        fb_hint.setObjectName("MutedLabel")
        fb_hint.setWordWrap(True)
        self.fallback_list = QListWidget()
        self.fallback_list.setObjectName("StreamList")
        self.fallback_list.setWordWrap(True)
        self.fallback_list.setTextElideMode(Qt.TextElideMode.ElideNone)
        fb_l.addWidget(fb_hint)
        fb_l.addWidget(self.fallback_list, 1)
        self.mode_stack.addWidget(page_fb)

        root.addWidget(self.mode_stack, 1)

        # Action Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)

        self.save_only_btn = QPushButton("Save Changes")
        self.save_only_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_only_btn.clicked.connect(lambda: self._on_save(resume=False))

        self.save_resume_btn = QPushButton("Save && Resume")
        self.save_resume_btn.setObjectName("SuccessButton")
        self.save_resume_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_resume_btn.clicked.connect(lambda: self._on_save(resume=True))

        btn_row.addStretch()
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(self.save_only_btn)
        btn_row.addWidget(self.save_resume_btn)
        root.addLayout(btn_row)

    def _populate_picker(self, res: StreamProbeResult) -> None:
        self._probed = res
        self.stream_picker.populate(res, existing_tracks=self.plan.tracks)

    def _populate_fallback_list(self) -> None:
        self.fallback_list.clear()
        for t in self.plan.tracks:
            badge = "✓ Saved" if t.has_valid_saved_file() else (
                "✕ Failed" if t.status == "failed" else "○ Pending"
            )
            item = QListWidgetItem(f"{badge}  •  {t.label}")
            item.setData(Qt.ItemDataRole.UserRole, t.track_id)
            item.setToolTip(f"{t.label}\nSelector: {t.select_expr or 'default'}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.fallback_list.addItem(item)

    def _reload_streams(self) -> None:
        if self._probe_worker and self._probe_worker.isRunning():
            return
        self.reload_btn.setEnabled(False)
        self.reload_btn.setText("Loading...")
        self.status_banner.setObjectName("InfoBanner")
        self.status_banner.style().unpolish(self.status_banner)
        self.status_banner.style().polish(self.status_banner)
        self.status_lbl.setObjectName("InfoText")
        self.status_lbl.setText("Fetching available video qualities, audio tracks, and subtitles...")
        self.status_banner.setVisible(True)

        self._probe_worker = _ReloadStreamsWorker(
            self.plan.n_m3u8dl_path, self.plan.options, self
        )
        self._probe_worker.succeeded.connect(self._on_reload_ok)
        self._probe_worker.failed.connect(self._on_reload_err)
        self._probe_worker.start()

    def _on_reload_ok(self, res: StreamProbeResult) -> None:
        self.reload_btn.setEnabled(True)
        self.reload_btn.setText("Reload Stream Options")
        self._populate_picker(res)
        self.mode_stack.setCurrentIndex(0)
        self.status_lbl.setText(
            f"Loaded {len(res.videos)} video(s), {len(res.audios)} audio(s), {len(res.subtitles)} subtitle(s)."
        )
        self.status_banner.setVisible(True)

    def _on_reload_err(self, err: str) -> None:
        self.reload_btn.setEnabled(True)
        self.reload_btn.setText("Reload Stream Options")
        self.status_banner.setObjectName("AlertBanner")
        self.status_banner.style().unpolish(self.status_banner)
        self.status_banner.style().polish(self.status_banner)
        self.status_lbl.setObjectName("AlertText")
        self.status_lbl.setText(f"Could not reload stream options: {err}")
        self.status_banner.setVisible(True)

    def _on_save(self, resume: bool) -> None:
        self.chosen_mux_format = self.mux_fmt_combo.currentText()
        self.chosen_save_name = self.save_name_edit.text().strip() or self.plan.save_name
        self.resume_after_save = resume

        if self.mode_stack.currentIndex() == 0 and self._probed is not None:
            sel_vid, sel_auds, sel_subs = self.stream_picker.selected_tracks()

            if sel_vid is None and not sel_auds and not sel_subs:
                QMessageBox.warning(
                    self,
                    "No Tracks Selected",
                    "Select at least one Video, Audio, or Subtitle track.",
                )
                return

            self.result_mode = "probed"
            self.selected_video = sel_vid
            self.selected_audios = sel_auds
            self.selected_subtitles = sel_subs
            self.accept()
            return

        # Fallback checklist mode
        kept: set[str] = set()
        for i in range(self.fallback_list.count()):
            it = self.fallback_list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                tid = it.data(Qt.ItemDataRole.UserRole)
                if tid:
                    kept.add(str(tid))
        if not kept:
            QMessageBox.warning(
                self,
                "No Tracks Kept",
                "Keep at least one track in the download plan.",
            )
            return

        self.result_mode = "kept_ids"
        self.kept_track_ids = kept
        self.accept()
