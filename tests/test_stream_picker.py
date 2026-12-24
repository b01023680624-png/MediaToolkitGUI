"""Tests for improved StreamTrack labels/tooltips and the full-width StreamPickerWidget."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.core.config import AppConfig
from app.core.streams import StreamProbeResult, StreamTrack
from app.ui.stream_picker import StreamPickerWidget
from app.ui.tabs.downloader_tab import DownloaderTab


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _sample_long_streams() -> StreamProbeResult:
    videos = [
        StreamTrack(
            kind="video",
            index=0,
            group_id="video-f1e2d3c4-a5b6-4c7d-8e9f-0123456789ab",
            resolution="3840x2160",
            bandwidth_bps=12_450_000,
            codecs="hev1.2.4.L150.B0",
            frame_rate="59.94",
            video_range="HDR10",
        ),
        StreamTrack(
            kind="video",
            index=1,
            group_id="video-11111111-2222-3333-4444-555555555555",
            resolution="1920x1080",
            bandwidth_bps=4_800_000,
            codecs="avc1.64002a",
            frame_rate="25",
        ),
    ]
    audios = [
        StreamTrack(
            kind="audio",
            index=2,
            group_id="audio-a3fd3a7c-d275-4e0e-85d1-7566e57163bf",
            bandwidth_bps=255_000,
            codecs="mp4a.40.2",
            channels="2",
        ),
        StreamTrack(
            kind="audio",
            index=3,
            group_id="audio-en-desc-99999999-8888-7777-6666-555555555555",
            bandwidth_bps=192_000,
            codecs="ec-3",
            channels="6",
            language="en-GB",
            name="English (Audio Description)",
            role="description",
        ),
        StreamTrack(
            kind="audio",
            index=4,
            group_id="audio-ar",
            bandwidth_bps=128_000,
            codecs="mp4a.40.2",
            channels="2",
            language="ar",
            name="Arabic",
        ),
    ]
    subtitles = [
        StreamTrack(
            kind="subtitle",
            index=5,
            group_id="subs",
            language="en-GB",
            name="British English (Closed Captions)",
            role="describes-music-and-sound",
            extension="vtt",
        ),
        StreamTrack(
            kind="subtitle",
            index=6,
            group_id="subs-ar",
            language="ar",
            name="Arabic (Standard)",
            role="forced",
            extension="srt",
        ),
    ]
    return StreamProbeResult(videos=videos, audios=audios, subtitles=subtitles)


def test_stream_track_labels_tooltips_and_detail_summary() -> None:
    res = _sample_long_streams()

    # UUID-only audio puts human-readable specs first and compacts the UUID at the end
    uuid_audio = res.audios[0]
    label = uuid_audio.display_label()
    assert label.startswith("255 Kbps")
    assert "2ch" in label
    assert "mp4a" in label
    assert "audio-a3fd3a7c…" in label
    assert "7566e57163bf" not in label  # UUID compacted in list label

    # Full untruncated metadata appears in detail_summary_line() and detail_tooltip()
    summary = uuid_audio.detail_summary_line()
    tooltip = uuid_audio.detail_tooltip()
    assert "audio-a3fd3a7c-d275-4e0e-85d1-7566e57163bf" in summary
    assert "mp4a.40.2" in summary
    assert "audio-a3fd3a7c-d275-4e0e-85d1-7566e57163bf" in tooltip
    assert "Codec: mp4a.40.2" in tooltip

    # Long subtitle preserves full role and name
    long_sub = res.subtitles[0]
    sub_label = long_sub.display_label()
    assert "British English (Closed Captions)" in sub_label
    assert "en-GB" in sub_label
    assert "describes-music-and-sound" in sub_label
    assert "VTT" in sub_label
    assert "Role: describes-music-and-sound" in long_sub.detail_tooltip()


def test_stream_picker_widget_tabs_wrap_search_best_only_and_details() -> None:
    _get_app()
    res = _sample_long_streams()
    picker = StreamPickerWidget(compact_height=False)
    picker.populate(res)

    # All 3 lists wrap text and disable ellipsis truncation
    for lst in (picker.video_list, picker.audio_list, picker.sub_list):
        assert lst.wordWrap() is True
        assert lst.textElideMode() == Qt.TextElideMode.ElideNone

    # Tab counts reflect loaded & checked counts
    assert picker.tabs.tabText(0) == "Video Quality (2)"
    assert picker.tabs.tabText(1) == "Audio Tracks (3/3)"
    assert picker.tabs.tabText(2) == "Subtitles (2/2)"

    # Tooltips contain full untruncated metadata
    assert "audio-a3fd3a7c-d275-4e0e-85d1-7566e57163bf" in picker.audio_list.item(0).toolTip()
    assert "describes-music-and-sound" in picker.sub_list.item(0).toolTip()

    # Best Only on Audio keeps only the highest-bitrate track checked
    picker.aud_best_btn.click()
    sel_vid, sel_auds, sel_subs = picker.selected_tracks()
    assert sel_vid == res.videos[0]
    assert len(sel_auds) == 1
    assert sel_auds[0].bandwidth_bps == 255_000
    assert picker.tabs.tabText(1) == "Audio Tracks (1/3)"
    assert "1 of 3" in picker.summary_lbl.text()

    # Filter subtitles for 'describes-music' hides Arabic without losing its check state
    picker.sub_filter_edit.setText("describes-music")
    assert picker.sub_list.item(0).isHidden() is False
    assert picker.sub_list.item(1).isHidden() is True
    # Clicking None while filtered unchecks only the visible British English subtitle
    picker.sub_none_btn.click()
    _, _, sel_subs = picker.selected_tracks()
    assert len(sel_subs) == 1
    assert sel_subs[0].language == "ar"

    # Switching to Subtitles tab updates the bottom Track Details inspector bar
    picker.sub_filter_edit.clear()
    picker.sub_list.setCurrentRow(0)
    picker.tabs.setCurrentIndex(2)
    assert "describes-music-and-sound" in picker.detail_lbl.text()
    assert "en-GB" in picker.detail_lbl.text()

    picker.close()


def test_downloader_tab_uses_stream_picker_and_syncs_filters() -> None:
    _get_app()
    tab = DownloaderTab(AppConfig())
    res = _sample_long_streams()
    tab.populate_stream_picker(res)

    assert tab.streams_card.isVisibleTo(tab) or not tab.streams_card.isHidden()
    assert tab.stream_picker.tabs.tabText(0) == "Video Quality (2)"

    # Click Best Only audio and confirm DownloaderTab command filters sync
    tab.stream_picker.aud_best_btn.click()
    sel_vid, sel_auds, _ = tab._selected_picker_tracks()
    assert sel_vid == res.videos[0]
    assert len(sel_auds) == 1
    assert tab.select_audio_combo.currentText() != "all"

    tab.close()
