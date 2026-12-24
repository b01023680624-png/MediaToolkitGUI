"""Full-width, spacious tabbed stream picker for Video Quality, Audio Tracks, and Subtitles."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.core.streams import (
    StreamProbeResult,
    StreamTrack,
    build_multi_track_selector,
    build_video_selector,
)

if TYPE_CHECKING:
    from app.core.download_pipeline import TrackTask


class StreamPickerWidget(QWidget):
    """Reusable full-width Video / Audio / Subtitle selector with search, summary, and full details."""

    selection_changed = Signal()

    def __init__(
        self,
        compact_height: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._compact_height = compact_height
        self._probed: StreamProbeResult | None = None
        self._sync_guard = False

        self._build_ui()
        self._connect_signals()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # ── Live Selection Summary Strip ──────────────────────────────────────────
        self.summary_bar = QFrame()
        self.summary_bar.setObjectName("StreamSummaryBar")
        sum_l = QHBoxLayout(self.summary_bar)
        sum_l.setContentsMargins(12, 8, 12, 8)
        sum_l.setSpacing(8)
        self.summary_lbl = QLabel("No streams loaded yet.")
        self.summary_lbl.setObjectName("InfoText")
        self.summary_lbl.setWordWrap(True)
        sum_l.addWidget(self.summary_lbl, 1)
        root.addWidget(self.summary_bar)

        # ── Full-Width Tabbed Lists ───────────────────────────────────────────────
        self.tabs = QTabWidget()
        self.tabs.setObjectName("StreamTabs")
        self.tabs.setDocumentMode(False)

        # Tab 0: Video Quality
        vid_tab = QWidget()
        vid_l = QVBoxLayout(vid_tab)
        vid_l.setContentsMargins(10, 10, 10, 10)
        vid_l.setSpacing(8)

        vid_bar = QHBoxLayout()
        vid_bar.setSpacing(8)
        vid_hint = QLabel("Select one video quality (or choose None for Audio Only):")
        vid_hint.setObjectName("MutedLabel")
        self.vid_best_btn = QPushButton("Best Quality")
        self.vid_best_btn.setObjectName("LinkButton")
        self.vid_best_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.vid_best_btn.setToolTip("Select the highest available video resolution and bitrate")
        vid_bar.addWidget(vid_hint, 1)
        vid_bar.addWidget(self.vid_best_btn)
        vid_l.addLayout(vid_bar)

        self.video_list = self._make_stream_list()
        vid_l.addWidget(self.video_list, 1)
        self.tabs.addTab(vid_tab, "Video Quality (0)")

        # Tab 1: Audio Tracks
        aud_tab = QWidget()
        aud_l = QVBoxLayout(aud_tab)
        aud_l.setContentsMargins(10, 10, 10, 10)
        aud_l.setSpacing(8)

        aud_bar = QHBoxLayout()
        aud_bar.setSpacing(6)
        self.audio_filter_edit = QLineEdit()
        self.audio_filter_edit.setPlaceholderText("Filter audio tracks (e.g. English, ar, 255 Kbps, 6ch)...")
        self.audio_filter_edit.setClearButtonEnabled(True)

        self.aud_best_btn = QPushButton("Best Only")
        self.aud_best_btn.setObjectName("LinkButton")
        self.aud_best_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.aud_best_btn.setToolTip("Keep only the highest-bitrate audio track checked")

        self.aud_all_btn = QPushButton("All")
        self.aud_all_btn.setObjectName("LinkButton")
        self.aud_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.aud_all_btn.setToolTip("Check all visible audio tracks")

        self.aud_none_btn = QPushButton("None")
        self.aud_none_btn.setObjectName("LinkButton")
        self.aud_none_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.aud_none_btn.setToolTip("Uncheck all visible audio tracks")

        aud_bar.addWidget(self.audio_filter_edit, 1)
        aud_bar.addWidget(self.aud_best_btn)
        aud_bar.addWidget(self.aud_all_btn)
        aud_bar.addWidget(self.aud_none_btn)
        aud_l.addLayout(aud_bar)

        self.audio_list = self._make_stream_list()
        aud_l.addWidget(self.audio_list, 1)
        self.tabs.addTab(aud_tab, "Audio Tracks (0)")

        # Tab 2: Subtitles
        sub_tab = QWidget()
        sub_l = QVBoxLayout(sub_tab)
        sub_l.setContentsMargins(10, 10, 10, 10)
        sub_l.setSpacing(8)

        sub_bar = QHBoxLayout()
        sub_bar.setSpacing(6)
        self.sub_filter_edit = QLineEdit()
        self.sub_filter_edit.setPlaceholderText("Filter subtitles (e.g. English, en-GB, Arabic, forced, describes-music)...")
        self.sub_filter_edit.setClearButtonEnabled(True)

        self.sub_all_btn = QPushButton("All")
        self.sub_all_btn.setObjectName("LinkButton")
        self.sub_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sub_all_btn.setToolTip("Check all visible subtitles")

        self.sub_none_btn = QPushButton("None")
        self.sub_none_btn.setObjectName("LinkButton")
        self.sub_none_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sub_none_btn.setToolTip("Uncheck all visible subtitles")

        sub_bar.addWidget(self.sub_filter_edit, 1)
        sub_bar.addWidget(self.sub_all_btn)
        sub_bar.addWidget(self.sub_none_btn)
        sub_l.addLayout(sub_bar)

        self.sub_list = self._make_stream_list()
        sub_l.addWidget(self.sub_list, 1)
        self.tabs.addTab(sub_tab, "Subtitles (0)")

        root.addWidget(self.tabs, 1)

        # ── Full Untruncated Track Details Inspector ──────────────────────────────
        self.detail_bar = QFrame()
        self.detail_bar.setObjectName("StreamDetailBar")
        det_l = QHBoxLayout(self.detail_bar)
        det_l.setContentsMargins(12, 8, 12, 8)
        det_l.setSpacing(8)
        det_caption = QLabel("Track Details:")
        det_caption.setObjectName("MutedLabel")
        self.detail_lbl = QLabel("Click any video, audio, or subtitle row to inspect its full stream metadata.")
        self.detail_lbl.setObjectName("StreamDetailText")
        self.detail_lbl.setWordWrap(True)
        self.detail_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        det_l.addWidget(det_caption, 0, Qt.AlignmentFlag.AlignTop)
        det_l.addWidget(self.detail_lbl, 1)
        root.addWidget(self.detail_bar)

    def _make_stream_list(self) -> QListWidget:
        lst = QListWidget()
        lst.setObjectName("StreamList")
        lst.setWordWrap(True)
        lst.setTextElideMode(Qt.TextElideMode.ElideNone)
        lst.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lst.setSpacing(2)
        if self._compact_height:
            lst.setMinimumHeight(185)
            lst.setMaximumHeight(260)
        else:
            lst.setMinimumHeight(210)
        return lst

    def _connect_signals(self) -> None:
        self.video_list.currentRowChanged.connect(self._on_video_changed)
        self.audio_list.itemChanged.connect(self._on_checkable_changed)
        self.sub_list.itemChanged.connect(self._on_checkable_changed)

        self.audio_list.currentItemChanged.connect(lambda cur, _prev: self._update_detail_for_item(cur))
        self.sub_list.currentItemChanged.connect(lambda cur, _prev: self._update_detail_for_item(cur))
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.vid_best_btn.clicked.connect(self._select_best_video)
        self.aud_best_btn.clicked.connect(self.select_best_audio_only)
        self.aud_all_btn.clicked.connect(lambda: self._set_visible_checked(self.audio_list, True))
        self.aud_none_btn.clicked.connect(lambda: self._set_visible_checked(self.audio_list, False))
        self.sub_all_btn.clicked.connect(lambda: self._set_visible_checked(self.sub_list, True))
        self.sub_none_btn.clicked.connect(lambda: self._set_visible_checked(self.sub_list, False))

        self.audio_filter_edit.textChanged.connect(
            lambda txt: self._apply_filter(self.audio_list, txt)
        )
        self.sub_filter_edit.textChanged.connect(
            lambda txt: self._apply_filter(self.sub_list, txt)
        )

    # ── Public API ────────────────────────────────────────────────────────────────

    @staticmethod
    def _existing_track_state(
        existing_tracks: list[TrackTask] | None, kind: str, select_expr: str
    ) -> tuple[bool, bool]:
        """Return (is_in_plan, is_saved_on_disk) for a candidate (kind, select_expr)."""
        if not existing_tracks:
            return False, False
        for t in existing_tracks:
            if t.kind == kind and t.select_expr == select_expr:
                return True, t.has_valid_saved_file()
        return False, False

    def populate(
        self,
        result: StreamProbeResult,
        existing_tracks: list[TrackTask] | None = None,
    ) -> None:
        """Populate Video, Audio, and Subtitle tabs from a StreamProbeResult."""
        self._probed = result
        self._sync_guard = True
        try:
            self.audio_filter_edit.clear()
            self.sub_filter_edit.clear()

            any_per_track = bool(
                existing_tracks and any(t.kind != "all" for t in existing_tracks)
            )

            # 1. Video Quality
            self.video_list.clear()
            matched_vid_row = -1
            for row, v in enumerate(result.videos):
                label = v.display_label()
                if existing_tracks is not None:
                    sv, _ = build_video_selector(v, result.videos)
                    in_plan, is_saved = self._existing_track_state(existing_tracks, "video", sv)
                    if is_saved:
                        label = f"✓ Saved  •  {label}"
                    if in_plan:
                        matched_vid_row = row
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, v)
                item.setToolTip(v.detail_tooltip())
                self.video_list.addItem(item)

            if result.videos:
                no_vid = QListWidgetItem("None (Audio Only)")
                no_vid.setData(Qt.ItemDataRole.UserRole, None)
                no_vid.setToolTip("Do not download any video stream (audio/subtitles only).")
                self.video_list.addItem(no_vid)
                has_any_video_in_plan = bool(
                    existing_tracks and any(t.kind == "video" for t in existing_tracks)
                )
                if matched_vid_row >= 0:
                    self.video_list.setCurrentRow(matched_vid_row)
                elif existing_tracks is not None and not has_any_video_in_plan and any_per_track:
                    self.video_list.setCurrentRow(len(result.videos))
                else:
                    self.video_list.setCurrentRow(0)
            else:
                empty = QListWidgetItem("No video streams found")
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
                self.video_list.addItem(empty)

            # 2. Audio Tracks
            self.audio_list.clear()
            if result.audios:
                for a in result.audios:
                    label = a.display_label()
                    checked = True
                    if existing_tracks is not None:
                        sa, _ = build_multi_track_selector([a], result.audios)
                        in_plan, is_saved = self._existing_track_state(existing_tracks, "audio", sa)
                        if is_saved:
                            label = f"✓ Saved  •  {label}"
                        checked = in_plan if any_per_track else True
                    item = QListWidgetItem(label)
                    item.setData(Qt.ItemDataRole.UserRole, a)
                    item.setToolTip(a.detail_tooltip())
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(
                        Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                    )
                    self.audio_list.addItem(item)
                self.audio_list.setCurrentRow(0)
            else:
                empty = QListWidgetItem("Included in video / none separate")
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
                self.audio_list.addItem(empty)

            # 3. Subtitles
            self.sub_list.clear()
            if result.subtitles:
                for s in result.subtitles:
                    label = s.display_label()
                    checked = True
                    if existing_tracks is not None:
                        ss, _ = build_multi_track_selector([s], result.subtitles)
                        in_plan, is_saved = self._existing_track_state(existing_tracks, "subtitle", ss)
                        if is_saved:
                            label = f"✓ Saved  •  {label}"
                        checked = in_plan if any_per_track else True
                    item = QListWidgetItem(label)
                    item.setData(Qt.ItemDataRole.UserRole, s)
                    item.setToolTip(s.detail_tooltip())
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(
                        Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                    )
                    self.sub_list.addItem(item)
                self.sub_list.setCurrentRow(0)
            else:
                empty = QListWidgetItem("No subtitles in stream")
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
                self.sub_list.addItem(empty)

        finally:
            self._sync_guard = False

        self._refresh_summary_and_tab_titles()
        self._on_tab_changed(self.tabs.currentIndex())

    def selected_tracks(
        self,
    ) -> tuple[StreamTrack | None, list[StreamTrack], list[StreamTrack]]:
        """Return (selected_video, selected_audios, selected_subtitles)."""
        if self._probed is None:
            return None, [], []

        cur_item = self.video_list.currentItem()
        sel_video: StreamTrack | None = (
            cur_item.data(Qt.ItemDataRole.UserRole) if cur_item is not None else None
        )

        sel_audios: list[StreamTrack] = []
        for i in range(self.audio_list.count()):
            it = self.audio_list.item(i)
            if (it.flags() & Qt.ItemFlag.ItemIsUserCheckable) and it.checkState() == Qt.CheckState.Checked:
                tr = it.data(Qt.ItemDataRole.UserRole)
                if tr is not None:
                    sel_audios.append(tr)

        sel_subs: list[StreamTrack] = []
        for i in range(self.sub_list.count()):
            it = self.sub_list.item(i)
            if (it.flags() & Qt.ItemFlag.ItemIsUserCheckable) and it.checkState() == Qt.CheckState.Checked:
                tr = it.data(Qt.ItemDataRole.UserRole)
                if tr is not None:
                    sel_subs.append(tr)

        return sel_video, sel_audios, sel_subs

    def select_best_audio_only(self) -> None:
        """Uncheck all audio tracks except the first (highest-bitrate) audio track."""
        self._sync_guard = True
        try:
            checked_first = False
            for i in range(self.audio_list.count()):
                it = self.audio_list.item(i)
                if it.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    if not checked_first:
                        it.setCheckState(Qt.CheckState.Checked)
                        checked_first = True
                    else:
                        it.setCheckState(Qt.CheckState.Unchecked)
        finally:
            self._sync_guard = False
        self._refresh_summary_and_tab_titles()
        self.selection_changed.emit()

    # ── Internal Helpers ──────────────────────────────────────────────────────────

    def _select_best_video(self) -> None:
        if self._probed and self._probed.videos and self.video_list.count() > 0:
            self.video_list.setCurrentRow(0)

    def _set_visible_checked(self, lst: QListWidget, checked: bool) -> None:
        self._sync_guard = True
        try:
            state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            for i in range(lst.count()):
                it = lst.item(i)
                if not it.isHidden() and (it.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                    it.setCheckState(state)
        finally:
            self._sync_guard = False
        self._refresh_summary_and_tab_titles()
        self.selection_changed.emit()

    @staticmethod
    def _apply_filter(lst: QListWidget, query: str) -> None:
        q = query.strip().lower()
        for i in range(lst.count()):
            it = lst.item(i)
            track: StreamTrack | None = it.data(Qt.ItemDataRole.UserRole)
            if track is None:
                it.setHidden(False)
                continue
            if not q:
                it.setHidden(False)
                continue
            haystack = f"{it.text()} {track.detail_summary_line()}".lower()
            it.setHidden(q not in haystack)

    def _on_video_changed(self, _row: int) -> None:
        if self._sync_guard:
            return
        self._refresh_summary_and_tab_titles()
        self._update_detail_for_item(self.video_list.currentItem())
        self.selection_changed.emit()

    def _on_checkable_changed(self, item: QListWidgetItem) -> None:
        if self._sync_guard:
            return
        self._refresh_summary_and_tab_titles()
        self._update_detail_for_item(item)
        self.selection_changed.emit()

    def _on_tab_changed(self, index: int) -> None:
        lst = {0: self.video_list, 1: self.audio_list, 2: self.sub_list}.get(index)
        if lst is None:
            return
        cur = lst.currentItem()
        if cur is None and lst.count() > 0:
            cur = lst.item(0)
        self._update_detail_for_item(cur)

    def _update_detail_for_item(self, item: QListWidgetItem | None) -> None:
        if item is None:
            self.detail_lbl.setText("Click any video, audio, or subtitle row to inspect its full stream metadata.")
            return
        track: StreamTrack | None = item.data(Qt.ItemDataRole.UserRole)
        if track is None:
            self.detail_lbl.setText(item.text())
            return
        self.detail_lbl.setText(track.detail_summary_line())

    def _refresh_summary_and_tab_titles(self) -> None:
        if self._probed is None:
            self.tabs.setTabText(0, "Video Quality (0)")
            self.tabs.setTabText(1, "Audio Tracks (0)")
            self.tabs.setTabText(2, "Subtitles (0)")
            self.summary_lbl.setText("No streams loaded yet.")
            return

        sel_vid, sel_auds, sel_subs = self.selected_tracks()
        n_vid = len(self._probed.videos)
        n_aud = len(self._probed.audios)
        n_sub = len(self._probed.subtitles)

        self.tabs.setTabText(0, f"Video Quality ({n_vid})")
        self.tabs.setTabText(
            1,
            f"Audio Tracks ({len(sel_auds)}/{n_aud})" if n_aud else "Audio Tracks (0)",
        )
        self.tabs.setTabText(
            2,
            f"Subtitles ({len(sel_subs)}/{n_sub})" if n_sub else "Subtitles (0)",
        )

        if sel_vid is not None:
            vid_txt = sel_vid.display_label()
        elif n_vid > 0:
            vid_txt = "None (Audio Only)"
        else:
            vid_txt = "None"

        if n_aud == 0:
            aud_txt = "Included"
        elif len(sel_auds) == 0:
            aud_txt = "None"
        elif len(sel_auds) == 1:
            aud_txt = f"1 of {n_aud} ({sel_auds[0].display_label()})"
        else:
            aud_txt = f"{len(sel_auds)} of {n_aud} selected"

        if n_sub == 0:
            sub_txt = "None"
        elif len(sel_subs) == 0:
            sub_txt = "None"
        elif len(sel_subs) == 1:
            sub_txt = f"1 of {n_sub} ({sel_subs[0].display_label()})"
        else:
            sub_txt = f"{len(sel_subs)} of {n_sub} selected"

        self.summary_lbl.setText(
            f"Selected  —  Video: {vid_txt}   |   Audio: {aud_txt}   |   Subtitles: {sub_txt}"
        )
