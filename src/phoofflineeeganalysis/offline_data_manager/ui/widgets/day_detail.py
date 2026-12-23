"""Right-column Day Detail inspector: tab filters, stream chips, context menu, Compute, and Open in Timeline CTA."""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PyQt5.QtCore import QEvent, QItemSelectionModel, QPoint, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetrics, QPen
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from phopylslhelper.datetime_helpers import format_time_of_day_12h
from phoofflineeeganalysis.offline_data_manager.screen_recording_analysis import is_ddagrab_desktop_filename
from phoofflineeeganalysis.offline_data_manager.ui.design_tokens import DesignTokens
from phoofflineeeganalysis.offline_data_manager.ui.sample_data import SAMPLE_ANCHOR_DAY, sample_day_records

BEHAVIOR_VIDEO_CATEGORIES: Tuple[str, ...] = ("WebcamRecordings",)
EYE_VIDEO_CATEGORIES: Tuple[str, ...] = ("EyeRecordings",)


def is_behavior_video_record(rec: Optional[Dict[str, Any]]) -> bool:
    return isinstance(rec, dict) and rec.get("kind") == "video" and str(rec.get("category") or "") in BEHAVIOR_VIDEO_CATEGORIES


def is_eye_video_record(rec: Optional[Dict[str, Any]]) -> bool:
    return isinstance(rec, dict) and rec.get("kind") == "video" and str(rec.get("category") or "") in EYE_VIDEO_CATEGORIES


def is_interaction_record(rec: Optional[Dict[str, Any]]) -> bool:
    return isinstance(rec, dict) and (rec.get("kind") == "events" or str(rec.get("category") or "") == "InteractionEvents")


def is_screen_desktop_record(rec: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(rec, dict) or rec.get("kind") != "video" or str(rec.get("category") or "") != "ScreenRecordings":
        return False
    return is_ddagrab_desktop_filename(rec.get("filename") or rec.get("path") or rec.get("video_path"))


def day_record_chip_labels(record: Dict[str, Any]) -> List[str]:
    """Short chips painted on a day-detail row (streams, coverage, routine, behavior)."""
    kind = str(record.get("kind") or "session")
    chips: List[str] = [str(chip) for chip in (record.get("streams") or [])]
    if record.get("fif_path"):
        chips.append("FIF")
    if record.get("mat_path"):
        chips.append("MAT")
    coverage_label = record.get("coverage_label")
    if kind == "session" and coverage_label:
        chips.append(str(coverage_label))
    routine_name = str(record.get("routine_name") or "").strip()
    if kind == "session" and routine_name:
        chips.append(f"Routine: {routine_name}")
    if is_behavior_video_record(record):
        chips.append(f"Behavior: {record.get('behavior_status') or 'pending'}")
    if is_interaction_record(record):
        chips.append(f"Interaction: {record.get('interaction_status') or 'pending'}")
    if is_screen_desktop_record(record):
        chips.append(f"Screen: {record.get('screen_status') or 'pending'}")
    if is_eye_video_record(record):
        chips.append(f"Eye: {record.get('eye_status') or 'pending'}")
    binge_n = int(record.get("binge_n_intervals") or 0)
    if kind == "session" and binge_n > 0:
        chips.append(f"Binge: {binge_n}")
    return chips


def _record_identity(record: Optional[Dict[str, Any]]) -> str:
    if not isinstance(record, dict):
        return ""
    return str(record.get("path") or record.get("xdf_path") or record.get("video_path") or record.get("filename") or "")


def _records_signature(records: Sequence[Dict[str, Any]]) -> Tuple:
    rows = []
    for rec in records:
        rows.append(
            (
                rec.get("kind"),
                rec.get("path"),
                rec.get("status"),
                rec.get("filename"),
                rec.get("coverage_label"),
                rec.get("behavior_status"),
                rec.get("interaction_status"),
                rec.get("screen_status"),
                rec.get("eye_status"),
                rec.get("duration_sec"),
                tuple(rec.get("streams") or ()),
                rec.get("routine_name"),
                rec.get("binge_n_intervals"),
            )
        )
    ## END for rec in records...

    return tuple(rows)


def _ensure_detail_utc_day(day_date: datetime) -> datetime:
    if day_date.tzinfo is None:
        day_date = day_date.replace(tzinfo=timezone.utc)
    else:
        day_date = day_date.astimezone(timezone.utc)
    return day_date.replace(hour=0, minute=0, second=0, microsecond=0)


class _ComputePushButton(QPushButton):
    """Push button distinguishing regular LMB click (run compute) from Alt+LMB click (open options panel)."""

    computeClicked = pyqtSignal(bool)  # True -> Alt+LMB (open options), False -> regular LMB (start compute)

    def __init__(self, text: str = "Compute", parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self._alt_held_on_mouse: Optional[bool] = None
        self.clicked.connect(self._on_clicked)


    def mousePressEvent(self, event) -> None:
        if event is not None and event.button() == Qt.LeftButton:
            self._alt_held_on_mouse = bool(event.modifiers() & Qt.AltModifier)
        super().mousePressEvent(event)


    def mouseReleaseEvent(self, event) -> None:
        if event is not None and event.button() == Qt.LeftButton:
            self._alt_held_on_mouse = bool(self._alt_held_on_mouse or (event.modifiers() & Qt.AltModifier))
        super().mouseReleaseEvent(event)


    def _on_clicked(self) -> None:
        if self._alt_held_on_mouse is not None:
            open_options = bool(self._alt_held_on_mouse)
            self._alt_held_on_mouse = None
        else:
            open_options = bool(QApplication.keyboardModifiers() & Qt.AltModifier)
        self.computeClicked.emit(open_options)


class _AltAwareMenu(QMenu):
    """Popup menu that stays open when pressing Alt and tracks Alt+LMB clicks on menu items."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.alt_clicked: bool = False


    def keyPressEvent(self, event) -> None:
        if event is not None and event.key() == Qt.Key_Alt:
            event.accept()
            return
        super().keyPressEvent(event)


    def keyReleaseEvent(self, event) -> None:
        if event is not None and event.key() == Qt.Key_Alt:
            event.accept()
            return
        super().keyReleaseEvent(event)


    def mousePressEvent(self, event) -> None:
        if event is not None and event.button() == Qt.LeftButton:
            self.alt_clicked = bool(event.modifiers() & Qt.AltModifier)
        super().mousePressEvent(event)


    def mouseReleaseEvent(self, event) -> None:
        if event is not None and event.button() == Qt.LeftButton:
            self.alt_clicked = bool(self.alt_clicked or (event.modifiers() & Qt.AltModifier))
        super().mouseReleaseEvent(event)


class DayRecordRowWidget(QWidget):
    """Rich row widget displaying tabular time, status/category badge, filename, duration, and stream chips."""

    def __init__(self, record: Dict[str, Any], parent: Optional[QWidget] = None):
        super().__init__(parent=parent)
        self.record = record
        vbox = QVBoxLayout(self)
        vbox.setContentsMargins(6, 5, 6, 5)
        vbox.setSpacing(3)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)

        rec_dt = record.get("recording_datetime")
        time_str = format_time_of_day_12h(rec_dt) if isinstance(rec_dt, datetime) else "--:--"
        time_lbl = QLabel(time_str, self)
        time_lbl.setFont(DesignTokens.mono_font(9, bold=True))
        top_row.addWidget(time_lbl)

        kind = str(record.get("kind") or "session")
        if kind == "session":
            status = str(record.get("status") or "discovered")
            badge = QLabel(status, self)
            badge.setFont(DesignTokens.mono_font(8, bold=True))
            badge.setStyleSheet(DesignTokens.status_badge_qss(status))
        else:
            category = str(record.get("category") or kind)
            label_map = {
                "Screenshots": "Screenshot",
                "AudioRecordings": "Audio",
                "InteractionEvents": "Interaction",
            }
            badge_text = label_map.get(category, f"Video:{category}")
            badge = QLabel(badge_text, self)
            badge.setFont(DesignTokens.mono_font(8))
            badge.setStyleSheet(DesignTokens.category_badge_qss(category))
        top_row.addWidget(badge)

        top_row.addStretch(1)

        dur = record.get("duration_sec")
        if dur is not None:
            dur_str = f"{float(dur) / 60.0:.1f} min"
        elif kind == "screenshot":
            dur_str = "still"
        else:
            dur_str = "dur ?"
        dur_lbl = QLabel(dur_str, self)
        dur_lbl.setObjectName("MutedLabel")
        dur_lbl.setFont(DesignTokens.mono_font(8))
        top_row.addWidget(dur_lbl)
        vbox.addLayout(top_row)

        fname = str(record.get("filename") or "item")
        fname_lbl = QLabel(fname, self)
        fname_lbl.setFont(DesignTokens.ui_font(9, bold=(kind == "session")))
        fname_lbl.setToolTip(str(record.get("path") or fname))
        vbox.addWidget(fname_lbl)

        chips: List[str] = list(record.get("streams") or [])
        if record.get("fif_path"):
            chips.append("FIF")
        if record.get("mat_path"):
            chips.append("MAT")
        coverage_label = record.get("coverage_label")
        if kind == "session" and coverage_label:
            chips.append(str(coverage_label))
        routine_name = str(record.get("routine_name") or "").strip()
        routine_chip = f"Routine: {routine_name}" if kind == "session" and routine_name else None
        if routine_chip:
            chips.append(routine_chip)
        behavior_chip = f"Behavior: {record.get('behavior_status') or 'pending'}" if is_behavior_video_record(record) else None
        if behavior_chip:
            chips.append(behavior_chip)
        interaction_chip = f"Interaction: {record.get('interaction_status') or 'pending'}" if is_interaction_record(record) else None
        if interaction_chip:
            chips.append(interaction_chip)
        screen_chip = f"Screen: {record.get('screen_status') or 'pending'}" if is_screen_desktop_record(record) else None
        if screen_chip:
            chips.append(screen_chip)
        eye_chip = f"Eye: {record.get('eye_status') or 'pending'}" if is_eye_video_record(record) else None
        if eye_chip:
            chips.append(eye_chip)
        binge_n = int(record.get("binge_n_intervals") or 0)
        binge_chip = f"Binge: {binge_n}" if kind == "session" and binge_n > 0 else None
        if binge_chip:
            chips.append(binge_chip)
        if chips:
            chip_row = QHBoxLayout()
            chip_row.setContentsMargins(0, 1, 0, 0)
            chip_row.setSpacing(4)
            missing = list(record.get("missing_computations") or [])
            stale = list(record.get("stale_computations") or [])
            coverage_tip_parts: List[str] = []
            if missing:
                coverage_tip_parts.append("missing: " + ", ".join(missing))
            if stale:
                coverage_tip_parts.append("stale: " + ", ".join(stale))
            coverage_tip = "; ".join(coverage_tip_parts) if coverage_tip_parts else "recipe complete"
            for chip_txt in chips:
                chip = QLabel(chip_txt, self)
                chip.setFont(DesignTokens.mono_font(8))
                chip.setStyleSheet(DesignTokens.stream_chip_qss())
                if coverage_label and str(chip_txt) == str(coverage_label):
                    chip.setToolTip(coverage_tip)
                if routine_chip and chip_txt == routine_chip:
                    rid = str(record.get("routine_id") or "")
                    chip.setToolTip(f"Lifestyle routine from PhoPyBehavioralHelper ({rid})" if rid else "Lifestyle routine from PhoPyBehavioralHelper")
                if behavior_chip and chip_txt == behavior_chip and record.get("behavior_status"):
                    chip.setStyleSheet(DesignTokens.status_badge_qss(str(record.get("behavior_status"))))
                    chip.setToolTip("Behavior features (presence / movement / drinking / medication candidates)")
                if interaction_chip and chip_txt == interaction_chip and record.get("interaction_status"):
                    chip.setStyleSheet(DesignTokens.status_badge_qss(str(record.get("interaction_status"))))
                    chip.setToolTip("Interaction events (focus, windows, UI actions, switch rate)")
                if screen_chip and chip_txt == screen_chip and record.get("screen_status"):
                    chip.setStyleSheet(DesignTokens.status_badge_qss(str(record.get("screen_status"))))
                    chip.setToolTip("Desktop screen recording (idle, window events, activity, frustration heuristic)")
                if eye_chip and chip_txt == eye_chip and record.get("eye_status"):
                    chip.setStyleSheet(DesignTokens.status_badge_qss(str(record.get("eye_status"))))
                    chip.setToolTip("Eye camera pupillometry (mEYE + classical ellipse)")
                if binge_chip and chip_txt == binge_chip:
                    chip.setToolTip("Binge epochs during the sleep period (IOGraph mouse or app focus)")
                chip_row.addWidget(chip)
            ## END for chip_txt in chips...

            chip_row.addStretch(1)
            vbox.addLayout(chip_row)


class DayRecordDelegate(QStyledItemDelegate):
    """Paints day-detail rows without a QWidget per item, so resize does not relayout hundreds of labels."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._font_time = DesignTokens.mono_font(9, bold=True)
        self._font_badge = DesignTokens.mono_font(8, bold=True)
        self._font_badge_plain = DesignTokens.mono_font(8)
        self._font_name = DesignTokens.ui_font(9, bold=True)
        self._font_name_plain = DesignTokens.ui_font(9)
        self._font_muted = DesignTokens.mono_font(8)
        self._font_chip = DesignTokens.mono_font(8)
        self._text = QColor(DesignTokens.Colors.TEXT_PRIMARY)
        self._muted = QColor(DesignTokens.Colors.TEXT_SECONDARY)
        self._chip_bg = QColor(DesignTokens.Colors.CHIP_BG)
        self._chip_border = QColor(DesignTokens.Colors.CHIP_BORDER)
        self._chip_text = QColor(DesignTokens.Colors.CHIP_TEXT)
        self._selected = QColor(DesignTokens.Colors.BG_SELECTED_ROW)


    def sizeHint(self, option, index) -> QSize:
        record = index.data(Qt.UserRole)
        chips = day_record_chip_labels(record) if isinstance(record, dict) else []
        return QSize(240, 74 if chips else 52)


    def paint(self, painter, option, index) -> None:
        record = index.data(Qt.UserRole)
        if not isinstance(record, dict):
            super().paint(painter, option, index)
            return
        painter.save()
        painter.setClipRect(option.rect)
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, self._selected)
        rect = option.rect.adjusted(8, 4, -8, -4)
        kind = str(record.get("kind") or "session")
        rec_dt = record.get("recording_datetime")
        time_str = format_time_of_day_12h(rec_dt) if isinstance(rec_dt, datetime) else "--:--"
        if kind == "session":
            badge_text = str(record.get("status") or "discovered")
            badge_color = QColor(DesignTokens.session_status_hex(badge_text))
            badge_font = self._font_badge
        else:
            category = str(record.get("category") or kind)
            label_map = {"Screenshots": "Screenshot", "AudioRecordings": "Audio", "InteractionEvents": "Interaction"}
            badge_text = label_map.get(category, f"Video:{category}")
            badge_color = QColor(DesignTokens.modality_hex(category))
            badge_font = self._font_badge_plain

        painter.setFont(self._font_time)
        painter.setPen(self._text)
        painter.drawText(QRect(rect.left(), rect.top(), 78, 18), Qt.AlignVCenter | Qt.AlignLeft, time_str)

        badge_metrics = QFontMetrics(badge_font)
        badge_w = min(160, badge_metrics.horizontalAdvance(badge_text) + 14)
        badge_rect = QRectF(float(rect.left() + 82), float(rect.top()), float(badge_w), 18.0)
        painter.setPen(QPen(badge_color))
        painter.setBrush(self._chip_bg)
        painter.drawRoundedRect(badge_rect, 3.0, 3.0)
        painter.setFont(badge_font)
        painter.drawText(badge_rect, Qt.AlignCenter, badge_text)

        dur = record.get("duration_sec")
        if dur is not None:
            dur_str = f"{float(dur) / 60.0:.1f} min"
        elif kind == "screenshot":
            dur_str = "still"
        else:
            dur_str = "dur ?"
        painter.setFont(self._font_muted)
        painter.setPen(self._muted)
        painter.drawText(QRect(rect.left(), rect.top(), rect.width(), 18), Qt.AlignVCenter | Qt.AlignRight, dur_str)

        painter.setFont(self._font_name if kind == "session" else self._font_name_plain)
        painter.setPen(self._text)
        fname = str(record.get("filename") or "item")
        name_width = max(20, rect.width())
        elided = QFontMetrics(painter.font()).elidedText(fname, Qt.ElideMiddle, name_width)
        painter.drawText(QRect(rect.left(), rect.top() + 20, rect.width(), 18), Qt.AlignVCenter | Qt.AlignLeft, elided)

        chip_font = self._font_chip
        chip_metrics = QFontMetrics(chip_font)
        painter.setFont(chip_font)
        x = float(rect.left())
        y = float(rect.top() + 42)
        right = float(rect.right())
        for chip_txt in day_record_chip_labels(record):
            chip_w = float(chip_metrics.horizontalAdvance(chip_txt) + 12)
            if x + chip_w > right:
                break
            chip_rect = QRectF(x, y, chip_w, 16.0)
            painter.setPen(QPen(self._chip_border))
            painter.setBrush(self._chip_bg)
            painter.drawRoundedRect(chip_rect, 3.0, 3.0)
            painter.setPen(self._chip_text)
            painter.drawText(chip_rect, Qt.AlignCenter, chip_txt)
            x += chip_w + 4.0
        ## END for chip_txt in day_record_chip_labels(record)...

        painter.restore()


    def helpEvent(self, event, view, option, index) -> bool:
        if event is not None and event.type() == QEvent.ToolTip:
            record = index.data(Qt.UserRole)
            tip = ""
            if isinstance(record, dict):
                tip = str(record.get("path") or record.get("filename") or "")
                missing = list(record.get("missing_computations") or [])
                stale = list(record.get("stale_computations") or [])
                extra = []
                if missing:
                    extra.append("missing: " + ", ".join(str(item) for item in missing))
                if stale:
                    extra.append("stale: " + ", ".join(str(item) for item in stale))
                if extra:
                    tip = tip + "\n" + "; ".join(extra)
            if tip:
                QToolTip.showText(event.globalPos(), tip, view)
            else:
                QToolTip.hideText()
            return True
        return super().helpEvent(event, view, option, index)


class DayDetailPanel(QFrame):
    """Right-hand inspector (~360px) listing selected-day recordings with tab filters, Compute, and Timeline CTA."""

    computeSessionRequested = pyqtSignal(object, bool)  # (records: List[Dict[str, Any]], open_options: bool)
    openInTimelineRequested = pyqtSignal(object)  # Dict[str, Any] (legacy single-session signal)
    openSessionsInTimelineRequested = pyqtSignal(list, str)  # (records: List[Dict[str, Any]], mode: 'append' | 'replace')
    openBatchLabRequested = pyqtSignal(list)  # records: List[Dict[str, Any]]
    computeBehaviorRequested = pyqtSignal(list, bool)  # (webcam video records, force recompute)
    computeInteractionRequested = pyqtSignal(list, bool)  # (interaction JSONL records, force recompute)
    computeScreenRequested = pyqtSignal(list, bool)  # (ddagrab desktop video records, force recompute)
    computeEyeRequested = pyqtSignal(list, bool)  # (eye camera video records, force recompute)
    statusMessage = pyqtSignal(str, int)

    _TABS: Tuple[Tuple[str, str], ...] = (
        ("all", "All"),
        ("session", "EEG"),
        ("video", "Video"),
        ("screenshot", "Screenshots"),
        ("audio", "Audio"),
        ("events", "Interaction"),
    )

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent=parent)
        self.setObjectName("DayDetailPanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMinimumWidth(310)

        self._current_day: Optional[datetime] = None
        self._current_days: List[datetime] = []
        self._all_records: List[Dict[str, Any]] = []
        self._active_tab: str = "all"
        self._job_running: bool = False
        self._allow_compute_enqueue: bool = False
        self._visible_signature: Optional[Tuple] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(DesignTokens.Spacing.LG, DesignTokens.Spacing.LG, DesignTokens.Spacing.LG, DesignTokens.Spacing.LG)
        root.setSpacing(DesignTokens.Spacing.MD)

        self.day_header_label = QLabel("Select a day", self)
        self.day_header_label.setObjectName("PanelTitle")
        self.day_header_label.setWordWrap(True)
        root.addWidget(self.day_header_label)

        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(4)
        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)
        self._tab_buttons: Dict[str, QPushButton] = {}
        for tab_key, tab_title in self._TABS:
            btn = QPushButton(tab_title, self)
            btn.setObjectName("TabFilterButton")
            btn.setCheckable(True)
            if tab_key == "all":
                btn.setChecked(True)
            btn.clicked.connect(lambda _checked=False, k=tab_key: self._on_tab_selected(k))
            self._tab_group.addButton(btn)
            self._tab_buttons[tab_key] = btn
            tabs_row.addWidget(btn)
        ## END for tab_key, tab_title in self._TABS...

        root.addLayout(tabs_row)

        self.records_list = QListWidget(self)
        self.records_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.records_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.records_list.setLayoutMode(QListView.Batched)
        self.records_list.setBatchSize(24)
        self.records_list.setItemDelegate(DayRecordDelegate(self.records_list))
        self.records_list.setUniformItemSizes(False)
        self.records_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.records_list.customContextMenuRequested.connect(self._on_context_menu)
        self.records_list.currentItemChanged.connect(self._on_selection_changed)
        self.records_list.itemSelectionChanged.connect(self._on_item_selection_changed)
        self.records_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        root.addWidget(self.records_list, stretch=1)

        sec_row = QHBoxLayout()
        sec_row.setSpacing(DesignTokens.Spacing.SM)
        self.btn_reveal = QPushButton("Reveal in Explorer", self)
        self.btn_reveal.setEnabled(False)
        self.btn_reveal.clicked.connect(lambda: self._reveal_record(self.selected_record()))
        sec_row.addWidget(self.btn_reveal)

        self.btn_copy_path = QPushButton("Copy Path", self)
        self.btn_copy_path.setEnabled(False)
        self.btn_copy_path.clicked.connect(lambda: self._copy_record_path(self.selected_record()))
        sec_row.addWidget(self.btn_copy_path)

        self.btn_open_day_timeline = QPushButton("Open Day", self)
        self.btn_open_day_timeline.setEnabled(False)
        self.btn_open_day_timeline.setToolTip("LMB: Add/merge all EEG sessions from the selected day(s) into pyPhoTimeline\nShift+LMB: Replace timeline with all EEG sessions from the selected day(s)\nAlt+LMB: Skip pyramid bundles (load raw XDF / MNE raws)")
        self.btn_open_day_timeline.clicked.connect(self._on_open_day_timeline_clicked)
        sec_row.addWidget(self.btn_open_day_timeline)

        self.btn_compute_behavior = QPushButton("Behavior", self)
        self.btn_compute_behavior.setEnabled(False)
        self.btn_compute_behavior.setToolTip("LMB: Run behavior analyses for selected webcam video(s), or all webcam videos in the selected day(s) if none selected\nShift+LMB: Force recompute (ignore cached features)")
        self.btn_compute_behavior.clicked.connect(self._on_compute_behavior_clicked)
        sec_row.addWidget(self.btn_compute_behavior)

        self.btn_compute_interaction = QPushButton("Interaction", self)
        self.btn_compute_interaction.setEnabled(False)
        self.btn_compute_interaction.setToolTip("LMB: Run interaction analyses for selected JSONL log(s), or all interaction logs in the selected day(s) if none selected\nShift+LMB: Force recompute")
        self.btn_compute_interaction.clicked.connect(self._on_compute_interaction_clicked)
        sec_row.addWidget(self.btn_compute_interaction)

        self.btn_compute_screen = QPushButton("Screen", self)
        self.btn_compute_screen.setEnabled(False)
        self.btn_compute_screen.setToolTip("LMB: Run screen analyses for selected desktop video(s), or all desktop videos in the selected day(s) if none selected\nShift+LMB: Force recompute")
        self.btn_compute_screen.clicked.connect(self._on_compute_screen_clicked)
        sec_row.addWidget(self.btn_compute_screen)

        self.btn_compute_eye = QPushButton("Eye", self)
        self.btn_compute_eye.setEnabled(False)
        self.btn_compute_eye.setToolTip("LMB: Run eye tracking / pupillometry for selected eye video(s), or all eye videos in the selected day(s) if none selected\nShift+LMB: Force recompute")
        self.btn_compute_eye.clicked.connect(self._on_compute_eye_clicked)
        sec_row.addWidget(self.btn_compute_eye)
        root.addLayout(sec_row)

        cta_row = QHBoxLayout()
        cta_row.setSpacing(DesignTokens.Spacing.SM)

        self.btn_compute = _ComputePushButton("Compute", self)
        self.btn_compute.setObjectName("ComputeButton")
        self.btn_compute.setEnabled(False)
        self.btn_compute.setToolTip("LMB: Compute selected .xdf session(s), or all EEG sessions in the selected day(s) if none selected\nAlt+LMB: Open Computation Options panel")
        self.btn_compute.computeClicked.connect(self._on_compute_clicked)
        cta_row.addWidget(self.btn_compute)

        self.btn_open_timeline = QPushButton("Open in Timeline", self)
        self.btn_open_timeline.setObjectName("PrimaryButton")
        self.btn_open_timeline.setEnabled(False)
        self.btn_open_timeline.setToolTip("LMB: Add/merge selected EEG session(s) (or all in selected day(s) if none selected) into pyPhoTimeline\nShift+LMB: Replace running timeline with selection\nAlt+LMB: Skip pyramid bundles (load raw XDF / MNE raws)")
        self.btn_open_timeline.clicked.connect(self._on_open_timeline_clicked)
        cta_row.addWidget(self.btn_open_timeline, stretch=1)

        self.btn_open_batch_lab = QPushButton("Batch Lab", self)
        self.btn_open_batch_lab.setEnabled(False)
        self.btn_open_batch_lab.setToolTip("Open selected EEG session(s) (or all EEG in selected day(s)) in the Batch Analysis Lab for cross-session results")
        self.btn_open_batch_lab.clicked.connect(self._on_open_batch_lab_clicked)
        cta_row.addWidget(self.btn_open_batch_lab)
        root.addLayout(cta_row)


    def set_job_running(self, running: bool, *, allow_compute_enqueue: bool = False) -> None:
        self._job_running = bool(running)
        self._allow_compute_enqueue = bool(allow_compute_enqueue) and bool(running)
        self._update_action_states()


    def set_day_records(self, day: Optional[datetime] = None, records: Optional[List[Dict[str, Any]]] = None, *, days: Optional[Sequence[datetime]] = None) -> None:
        if days is not None:
            normalized = [_ensure_detail_utc_day(d) for d in days if isinstance(d, datetime)]
        elif day is not None:
            normalized = [_ensure_detail_utc_day(day)]
        else:
            normalized = []
        normalized = sorted(normalized, key=lambda d: d.timestamp())
        self._current_days = normalized
        self._current_day = normalized[-1] if normalized else None
        self._all_records = list(records or [])
        n_sess = sum(1 for r in self._all_records if r.get("kind") == "session")
        n_media = len(self._all_records) - n_sess
        routine_names = sorted({str(r.get("routine_name")).strip() for r in self._all_records if r.get("kind") == "session" and str(r.get("routine_name") or "").strip()})
        binge_n = max((int(r.get("binge_n_intervals") or 0) for r in self._all_records if r.get("kind") == "session"), default=0)
        binge_min = max((float(r.get("binge_n_minutes") or 0) for r in self._all_records if r.get("kind") == "session"), default=0.0)
        self.day_header_label.setText(self._format_days_header(normalized, n_sess, n_media, routine_names=routine_names, binge_n=binge_n, binge_min=binge_min))
        self._rebuild_list()


    @staticmethod
    def _format_days_header(days: Sequence[datetime], n_sess: int, n_media: int, *, routine_names: Optional[Sequence[str]] = None, binge_n: int = 0, binge_min: float = 0.0) -> str:
        suffix = f"{n_sess} session(s), {n_media} media"
        if routine_names:
            suffix = f"{suffix} · {', '.join(routine_names)}"
        if binge_n > 0:
            suffix = f"{suffix} · Binge: {binge_n} ({binge_min:.0f} min)"
        if not days:
            return "Select a day"
        if len(days) == 1:
            return f"{days[0].strftime('%Y-%m-%d')} — {suffix}"
        first, last = days[0], days[-1]
        contiguous = True
        for idx in range(1, len(days)):
            delta = (days[idx].date() - days[idx - 1].date()).days
            if delta != 1:
                contiguous = False
                break
        ## END for idx in range(1, len(days))...

        if contiguous:
            return f"{first.strftime('%Y-%m-%d')} → {last.strftime('%Y-%m-%d')} ({len(days)} days) — {suffix}"
        return f"{len(days)} days selected — {suffix}"


    def _on_tab_selected(self, tab_key: str) -> None:
        self._active_tab = tab_key
        self._rebuild_list()


    def _filtered_records(self) -> List[Dict[str, Any]]:
        if self._active_tab == "all":
            return list(self._all_records)
        return [r for r in self._all_records if str(r.get("kind") or "") == self._active_tab]


    def _rebuild_list(self) -> None:
        visible = self._filtered_records()
        signature = _records_signature(visible)
        if signature == self._visible_signature and self.records_list.count() == len(visible):
            self._update_action_states()
            return
        self._visible_signature = signature
        selected_keys = {_record_identity(rec) for rec in self.selected_records()}
        current_key = _record_identity(self.selected_record())
        self.records_list.setUpdatesEnabled(False)
        self.records_list.blockSignals(True)
        try:
            self.records_list.clear()
            current_item: Optional[QListWidgetItem] = None
            for record in visible:
                item = QListWidgetItem(self.records_list)
                item.setData(Qt.UserRole, record)
                chips = day_record_chip_labels(record)
                item.setSizeHint(QSize(240, 74 if chips else 52))
                self.records_list.addItem(item)
                identity = _record_identity(record)
                if identity and identity in selected_keys:
                    item.setSelected(True)
                if identity and identity == current_key:
                    current_item = item
            ## END for record in visible...

            if current_item is not None:
                self.records_list.setCurrentItem(current_item, QItemSelectionModel.NoUpdate)
        finally:
            self.records_list.blockSignals(False)
            self.records_list.setUpdatesEnabled(True)
        self._update_action_states()


    def selected_record(self) -> Optional[Dict[str, Any]]:
        item = self.records_list.currentItem()
        if item is None:
            sel = self.records_list.selectedItems()
            item = sel[0] if sel else None
        if item is None:
            return None
        payload = item.data(Qt.UserRole)
        return payload if isinstance(payload, dict) else None


    def selected_records(self) -> List[Dict[str, Any]]:
        """Return selected records in top-to-bottom list order (falls back to currentItem when single-focused)."""
        out: List[Dict[str, Any]] = []
        for row_idx in range(self.records_list.count()):
            it = self.records_list.item(row_idx)
            if it is not None and it.isSelected():
                payload = it.data(Qt.UserRole)
                if isinstance(payload, dict):
                    out.append(payload)
        ## END for row_idx in range(self.records_list.count())...

        if out:
            return out
        cur = self.selected_record()
        return [cur] if cur is not None else []


    def selected_eeg_records(self) -> List[Dict[str, Any]]:
        return [r for r in self.selected_records() if r.get("kind") == "session"]


    def day_eeg_records(self) -> List[Dict[str, Any]]:
        return [r for r in self._all_records if r.get("kind") == "session"]


    def day_behavior_video_records(self) -> List[Dict[str, Any]]:
        return [r for r in self._all_records if is_behavior_video_record(r)]


    def behavior_target_records(self) -> List[Dict[str, Any]]:
        """Webcam videos for behavior compute: selected webcam rows, else all day webcam videos when nothing is selected."""
        sel = [r for r in self.selected_records() if is_behavior_video_record(r)]
        if sel:
            return sel
        if not self.selected_records():
            return self.day_behavior_video_records()
        return []


    def _on_compute_behavior_clicked(self) -> None:
        targets = self.behavior_target_records()
        if not targets:
            return
        self.computeBehaviorRequested.emit(list(targets), bool(QApplication.keyboardModifiers() & Qt.ShiftModifier))


    def day_interaction_records(self) -> List[Dict[str, Any]]:
        return [r for r in self._all_records if is_interaction_record(r)]


    def interaction_target_records(self) -> List[Dict[str, Any]]:
        """JSONL logs for interaction compute: selected rows, else all day logs when nothing is selected."""
        sel = [r for r in self.selected_records() if is_interaction_record(r)]
        if sel:
            return sel
        if not self.selected_records():
            return self.day_interaction_records()
        return []


    def _on_compute_interaction_clicked(self) -> None:
        targets = self.interaction_target_records()
        if not targets:
            return
        self.computeInteractionRequested.emit(list(targets), bool(QApplication.keyboardModifiers() & Qt.ShiftModifier))


    def day_screen_desktop_records(self) -> List[Dict[str, Any]]:
        return [r for r in self._all_records if is_screen_desktop_record(r)]


    def screen_target_records(self) -> List[Dict[str, Any]]:
        """Desktop videos for screen compute: selected desktop rows, else all day desktop videos when nothing is selected."""
        sel = [r for r in self.selected_records() if is_screen_desktop_record(r)]
        if sel:
            return sel
        if not self.selected_records():
            return self.day_screen_desktop_records()
        return []


    def _on_compute_screen_clicked(self) -> None:
        targets = self.screen_target_records()
        if not targets:
            return
        self.computeScreenRequested.emit(list(targets), bool(QApplication.keyboardModifiers() & Qt.ShiftModifier))


    def day_eye_video_records(self) -> List[Dict[str, Any]]:
        return [r for r in self._all_records if is_eye_video_record(r)]


    def eye_target_records(self) -> List[Dict[str, Any]]:
        """Eye videos for pupillometry: selected eye rows, else all day eye videos when nothing is selected."""
        sel = [r for r in self.selected_records() if is_eye_video_record(r)]
        if sel:
            return sel
        if not self.selected_records():
            return self.day_eye_video_records()
        return []


    def _on_compute_eye_clicked(self) -> None:
        targets = self.eye_target_records()
        if not targets:
            return
        self.computeEyeRequested.emit(list(targets), bool(QApplication.keyboardModifiers() & Qt.ShiftModifier))


    def compute_target_eeg_records(self) -> List[Dict[str, Any]]:
        """EEG sessions for Compute: explicit multi/single selection, else all day EEG when nothing is selected."""
        sel_eeg = self.selected_eeg_records()
        if sel_eeg:
            return sel_eeg
        if not self.selected_records():
            return self.day_eeg_records()
        return []


    def _timeline_open_modifiers(self) -> Tuple[str, bool]:
        """Return ``(mode, prefer_cached_bundles)`` from current keyboard modifiers.

        Shift → replace mode; Alt → skip pyramid ``timeline_bundle.h5`` hydration.
        """
        mods = QApplication.keyboardModifiers()
        mode = "replace" if bool(mods & Qt.ShiftModifier) else "append"
        prefer_cached_bundles = not bool(mods & Qt.AltModifier)
        return mode, prefer_cached_bundles


    def _emit_open_sessions(self, records: List[Dict[str, Any]], mode: str = "append", *, prefer_cached_bundles: Optional[bool] = None) -> None:
        eeg_recs = [r for r in records if isinstance(r, dict) and r.get("kind") == "session"]
        if not eeg_recs:
            return
        mode_norm = "replace" if str(mode).lower() == "replace" else "append"
        if prefer_cached_bundles is not None:
            eeg_recs = [{**r, "prefer_cached_bundles": bool(prefer_cached_bundles)} for r in eeg_recs]
        if self.receivers(self.openSessionsInTimelineRequested) > 0:
            self.openSessionsInTimelineRequested.emit(eeg_recs, mode_norm)
        elif len(eeg_recs) == 1:
            self.openInTimelineRequested.emit(eeg_recs[0])
        else:
            self.openSessionsInTimelineRequested.emit(eeg_recs, mode_norm)


    def _on_selection_changed(self, _current: Optional[QListWidgetItem], _previous: Optional[QListWidgetItem]) -> None:
        self._update_action_states()


    def _on_item_selection_changed(self) -> None:
        self._update_action_states()


    def _update_action_states(self) -> None:
        sel_all = self.selected_records()
        sel_eeg = self.selected_eeg_records()
        day_eeg = self.day_eeg_records()
        compute_targets = self.compute_target_eeg_records()
        rec = self.selected_record()
        has_rec = rec is not None
        n_eeg = len(sel_eeg)
        n_compute = len(compute_targets)
        using_day_fallback = n_eeg == 0 and n_compute > 0

        self.btn_reveal.setEnabled(has_rec)
        self.btn_copy_path.setEnabled(has_rec)
        can_compute = n_compute >= 1 and (not self._job_running or self._allow_compute_enqueue)
        self.btn_compute.setEnabled(can_compute)
        queue_mode = bool(self._allow_compute_enqueue and n_compute >= 1)
        if queue_mode and using_day_fallback and n_compute > 1:
            self.btn_compute.setText(f"Queue All ({n_compute})")
        elif queue_mode and n_compute > 1:
            self.btn_compute.setText(f"Queue {n_compute}")
        elif queue_mode:
            self.btn_compute.setText("Queue")
        elif using_day_fallback and n_compute > 1:
            self.btn_compute.setText(f"Compute All ({n_compute})")
        elif n_compute > 1:
            self.btn_compute.setText(f"Compute {n_compute}")
        else:
            self.btn_compute.setText("Compute")
        n_gap_sessions = 0
        n_gap_stages = 0
        for r in compute_targets:
            missing = list(r.get("missing_computations") or [])
            stale = list(r.get("stale_computations") or [])
            gaps = len(missing) + len(stale)
            if gaps:
                n_gap_sessions += 1
                n_gap_stages += gaps
        ## END for r in compute_targets...

        if queue_mode:
            self.btn_compute.setToolTip(f"LMB: Add {n_compute} session(s) to the active compute queue\nAlt+LMB: Open Computation Options panel")
        elif n_gap_stages > 0:
            scope = "day" if using_day_fallback else "selected"
            self.btn_compute.setToolTip(f"LMB: Compute {n_gap_stages} missing/stale stage(s) across {n_gap_sessions} {scope} session(s)\nAlt+LMB: Open Computation Options panel")
        elif using_day_fallback:
            scope = "selected days" if len(self._current_days) > 1 else "this day"
            self.btn_compute.setToolTip(f"LMB: Compute all {n_compute} EEG session(s) on {scope}\nAlt+LMB: Open Computation Options panel")
        else:
            self.btn_compute.setToolTip("LMB: Compute selected .xdf session(s) with current options\nAlt+LMB: Open Computation Options panel")

        has_day_eeg = len(day_eeg) > 0
        multi_days = len(self._current_days) > 1
        self.btn_open_day_timeline.setEnabled(has_day_eeg)
        if not has_day_eeg:
            self.btn_open_day_timeline.setText("Open Days" if multi_days else "Open Day")
        elif multi_days:
            self.btn_open_day_timeline.setText(f"Open Days ({len(day_eeg)})")
        else:
            self.btn_open_day_timeline.setText(f"Open Day ({len(day_eeg)})")

        if n_eeg > 1:
            self.btn_open_timeline.setEnabled(True)
            self.btn_open_timeline.setText(f"Open {n_eeg} in Timeline")
        elif n_eeg == 1:
            self.btn_open_timeline.setEnabled(True)
            self.btn_open_timeline.setText("Open in Timeline")
        elif len(sel_all) == 0 and has_day_eeg:
            self.btn_open_timeline.setEnabled(True)
            self.btn_open_timeline.setText(f"Open All ({len(day_eeg)}) in Timeline" if len(day_eeg) > 1 else "Open in Timeline")
        else:
            self.btn_open_timeline.setEnabled(False)
            self.btn_open_timeline.setText("Open in Timeline")

        behavior_targets = self.behavior_target_records()
        self.btn_compute_behavior.setEnabled(len(behavior_targets) >= 1 and not self._job_running)
        self.btn_compute_behavior.setText(f"Behavior ({len(behavior_targets)})" if len(behavior_targets) > 1 else "Behavior")

        interaction_targets = self.interaction_target_records()
        self.btn_compute_interaction.setEnabled(len(interaction_targets) >= 1 and not self._job_running)
        self.btn_compute_interaction.setText(f"Interaction ({len(interaction_targets)})" if len(interaction_targets) > 1 else "Interaction")

        screen_targets = self.screen_target_records()
        self.btn_compute_screen.setEnabled(len(screen_targets) >= 1 and not self._job_running)
        self.btn_compute_screen.setText(f"Screen ({len(screen_targets)})" if len(screen_targets) > 1 else "Screen")

        eye_targets = self.eye_target_records()
        self.btn_compute_eye.setEnabled(len(eye_targets) >= 1 and not self._job_running)
        self.btn_compute_eye.setText(f"Eye ({len(eye_targets)})" if len(eye_targets) > 1 else "Eye")

        batch_targets = compute_targets
        self.btn_open_batch_lab.setEnabled(len(batch_targets) >= 1)
        if len(batch_targets) > 1:
            self.btn_open_batch_lab.setText(f"Batch Lab ({len(batch_targets)})")
        else:
            self.btn_open_batch_lab.setText("Batch Lab")


    def _on_open_batch_lab_clicked(self) -> None:
        targets = self.compute_target_eeg_records()
        if not targets:
            return
        self.openBatchLabRequested.emit(list(targets))


    def _on_compute_clicked(self, open_options: bool) -> None:
        targets = self.compute_target_eeg_records()
        if not targets:
            return
        self.computeSessionRequested.emit(list(targets), bool(open_options))


    def _on_open_day_timeline_clicked(self) -> None:
        day_eeg = self.day_eeg_records()
        if not day_eeg:
            return
        mode, prefer_cached_bundles = self._timeline_open_modifiers()
        self._emit_open_sessions(day_eeg, mode=mode, prefer_cached_bundles=prefer_cached_bundles)


    def _on_open_timeline_clicked(self) -> None:
        mode, prefer_cached_bundles = self._timeline_open_modifiers()
        sel_eeg = self.selected_eeg_records()
        if sel_eeg:
            self._emit_open_sessions(sel_eeg, mode=mode, prefer_cached_bundles=prefer_cached_bundles)
            return
        if not self.selected_records():
            day_eeg = self.day_eeg_records()
            if day_eeg:
                self._emit_open_sessions(day_eeg, mode=mode, prefer_cached_bundles=prefer_cached_bundles)


    def _on_item_double_clicked(self, item: QListWidgetItem) -> None:
        payload = item.data(Qt.UserRole)
        if not isinstance(payload, dict):
            return
        if payload.get("kind") == "session":
            self._emit_open_sessions([payload], mode="append")
        else:
            self._reveal_record(payload)


    def build_context_menu_for_record(self, rec: Dict[str, Any]) -> _AltAwareMenu:
        """Create the right-click context menu for *rec*, supporting multi-selected and full-day timeline handoff."""
        is_eeg = rec.get("kind") == "session"
        sel_eeg = self.selected_eeg_records()
        day_eeg = self.day_eeg_records()
        target_eeg = sel_eeg if (is_eeg and len(sel_eeg) > 1 and rec in sel_eeg) else ([rec] if is_eeg else [])

        menu = _AltAwareMenu(self)
        if is_eeg:
            if self._allow_compute_enqueue:
                compute_lbl = f"Queue {len(target_eeg)}\tAlt+Click: Options" if len(target_eeg) > 1 else "Queue\tAlt+Click: Options"
            else:
                compute_lbl = f"Compute {len(target_eeg)}\tAlt+Click: Options" if len(target_eeg) > 1 else "Compute\tAlt+Click: Options"
            act_compute = menu.addAction(compute_lbl)
            act_compute.setEnabled((not self._job_running) or self._allow_compute_enqueue)
            act_compute.setToolTip("LMB: Compute/queue with current options | Alt+LMB: Open Computation Options")
            act_compute.triggered.connect(
                lambda _checked=False, recs=list(target_eeg): self.computeSessionRequested.emit(
                    recs,
                    bool(menu.alt_clicked or (QApplication.keyboardModifiers() & Qt.AltModifier)),
                )
            )
            open_lbl = f"Open {len(target_eeg)} Selected in Timeline" if len(target_eeg) > 1 else "Open in Timeline"
            act_open = menu.addAction(open_lbl)
            act_open.triggered.connect(lambda _checked=False, recs=list(target_eeg): self._emit_open_sessions(recs, mode="append"))

            replace_lbl = f"Replace Timeline with {len(target_eeg)} Selected" if len(target_eeg) > 1 else "Replace Timeline with Session"
            act_replace = menu.addAction(replace_lbl)
            act_replace.triggered.connect(lambda _checked=False, recs=list(target_eeg): self._emit_open_sessions(recs, mode="replace"))

            if len(day_eeg) > 1:
                sel_lbl = "Selection" if len(self._current_days) > 1 else "Day"
                act_open_day = menu.addAction(f"Open All {sel_lbl} Sessions in Timeline ({len(day_eeg)})")
                act_open_day.triggered.connect(lambda _checked=False, recs=list(day_eeg): self._emit_open_sessions(recs, mode="append"))
                act_replace_day = menu.addAction(f"Replace Timeline with All {sel_lbl} Sessions ({len(day_eeg)})")
                act_replace_day.triggered.connect(lambda _checked=False, recs=list(day_eeg): self._emit_open_sessions(recs, mode="replace"))
            menu.addSeparator()
        elif len(day_eeg) >= 1:
            sel_lbl = "Selection" if len(self._current_days) > 1 else "Day"
            act_open_day = menu.addAction(f"Open All {sel_lbl} EEG Sessions in Timeline ({len(day_eeg)})")
            act_open_day.triggered.connect(lambda _checked=False, recs=list(day_eeg): self._emit_open_sessions(recs, mode="append"))
            menu.addSeparator()

        self._add_behavior_actions(menu, rec)
        self._add_interaction_actions(menu, rec)
        self._add_screen_actions(menu, rec)
        self._add_eye_actions(menu, rec)

        act_reveal = menu.addAction("Reveal in Explorer")
        act_reveal.triggered.connect(lambda _checked=False: self._reveal_record(rec))
        act_copy = menu.addAction("Copy Path")
        act_copy.triggered.connect(lambda _checked=False: self._copy_record_path(rec))
        act_source = menu.addAction("Show Containing Source Folder")
        act_source.triggered.connect(lambda _checked=False: self._show_source_folder(rec))
        return menu


    def _add_behavior_actions(self, menu: QMenu, rec: Optional[Dict[str, Any]]) -> None:
        """Behavior compute actions for webcam rows (selection) and for all webcam videos of the selected day(s)."""
        sel_videos = [r for r in self.selected_records() if is_behavior_video_record(r)]
        target = sel_videos if (rec is not None and rec in sel_videos) else ([rec] if is_behavior_video_record(rec) else [])
        day_videos = self.day_behavior_video_records()
        enabled = not self._job_running
        added = False
        if target:
            n_lbl = f" {len(target)} Videos" if len(target) > 1 else ""
            act = menu.addAction(f"Run Behavior Analysis{n_lbl}")
            act.setEnabled(enabled)
            act.triggered.connect(lambda _checked=False, recs=list(target): self.computeBehaviorRequested.emit(recs, False))
            act_force = menu.addAction(f"Re-run Behavior Analysis{n_lbl} (force)")
            act_force.setEnabled(enabled)
            act_force.triggered.connect(lambda _checked=False, recs=list(target): self.computeBehaviorRequested.emit(recs, True))
            added = True
        if len(day_videos) > len(target):
            sel_lbl = "Selection" if len(self._current_days) > 1 else "Day"
            act_day = menu.addAction(f"Run Behavior Analysis for All {sel_lbl} Webcam Videos ({len(day_videos)})")
            act_day.setEnabled(enabled)
            act_day.triggered.connect(lambda _checked=False, recs=list(day_videos): self.computeBehaviorRequested.emit(recs, False))
            added = True
        if added:
            menu.addSeparator()


    def _add_interaction_actions(self, menu: QMenu, rec: Optional[Dict[str, Any]]) -> None:
        sel_logs = [r for r in self.selected_records() if is_interaction_record(r)]
        target = sel_logs if (rec is not None and rec in sel_logs) else ([rec] if is_interaction_record(rec) else [])
        day_logs = self.day_interaction_records()
        enabled = not self._job_running
        added = False
        if target:
            n_lbl = f" {len(target)} Logs" if len(target) > 1 else ""
            act = menu.addAction(f"Run Interaction Analysis{n_lbl}")
            act.setEnabled(enabled)
            act.triggered.connect(lambda _checked=False, recs=list(target): self.computeInteractionRequested.emit(recs, False))
            act_force = menu.addAction(f"Re-run Interaction Analysis{n_lbl} (force)")
            act_force.setEnabled(enabled)
            act_force.triggered.connect(lambda _checked=False, recs=list(target): self.computeInteractionRequested.emit(recs, True))
            added = True
        if len(day_logs) > len(target):
            sel_lbl = "Selection" if len(self._current_days) > 1 else "Day"
            act_day = menu.addAction(f"Run Interaction Analysis for All {sel_lbl} Logs ({len(day_logs)})")
            act_day.setEnabled(enabled)
            act_day.triggered.connect(lambda _checked=False, recs=list(day_logs): self.computeInteractionRequested.emit(recs, False))
            added = True
        if added:
            menu.addSeparator()


    def _add_screen_actions(self, menu: QMenu, rec: Optional[Dict[str, Any]]) -> None:
        sel_videos = [r for r in self.selected_records() if is_screen_desktop_record(r)]
        target = sel_videos if (rec is not None and rec in sel_videos) else ([rec] if is_screen_desktop_record(rec) else [])
        day_videos = self.day_screen_desktop_records()
        enabled = not self._job_running
        added = False
        if target:
            n_lbl = f" {len(target)} Videos" if len(target) > 1 else ""
            act = menu.addAction(f"Run Screen Analysis{n_lbl}")
            act.setEnabled(enabled)
            act.triggered.connect(lambda _checked=False, recs=list(target): self.computeScreenRequested.emit(recs, False))
            act_force = menu.addAction(f"Re-run Screen Analysis{n_lbl} (force)")
            act_force.setEnabled(enabled)
            act_force.triggered.connect(lambda _checked=False, recs=list(target): self.computeScreenRequested.emit(recs, True))
            added = True
        if len(day_videos) > len(target):
            sel_lbl = "Selection" if len(self._current_days) > 1 else "Day"
            act_day = menu.addAction(f"Run Screen Analysis for All {sel_lbl} Desktop Videos ({len(day_videos)})")
            act_day.setEnabled(enabled)
            act_day.triggered.connect(lambda _checked=False, recs=list(day_videos): self.computeScreenRequested.emit(recs, False))
            added = True
        if added:
            menu.addSeparator()


    def _add_eye_actions(self, menu: QMenu, rec: Optional[Dict[str, Any]]) -> None:
        sel_videos = [r for r in self.selected_records() if is_eye_video_record(r)]
        target = sel_videos if (rec is not None and rec in sel_videos) else ([rec] if is_eye_video_record(rec) else [])
        day_videos = self.day_eye_video_records()
        enabled = not self._job_running
        added = False
        if target:
            n_lbl = f" {len(target)} Videos" if len(target) > 1 else ""
            act = menu.addAction(f"Run Eye Analysis{n_lbl}")
            act.setEnabled(enabled)
            act.triggered.connect(lambda _checked=False, recs=list(target): self.computeEyeRequested.emit(recs, False))
            act_force = menu.addAction(f"Re-run Eye Analysis{n_lbl} (force)")
            act_force.setEnabled(enabled)
            act_force.triggered.connect(lambda _checked=False, recs=list(target): self.computeEyeRequested.emit(recs, True))
            added = True
        if len(day_videos) > len(target):
            sel_lbl = "Selection" if len(self._current_days) > 1 else "Day"
            act_day = menu.addAction(f"Run Eye Analysis for All {sel_lbl} Eye Videos ({len(day_videos)})")
            act_day.setEnabled(enabled)
            act_day.triggered.connect(lambda _checked=False, recs=list(day_videos): self.computeEyeRequested.emit(recs, False))
            added = True
        if added:
            menu.addSeparator()


    def _on_context_menu(self, pos: QPoint) -> None:
        item = self.records_list.itemAt(pos)
        if item is None:
            day_eeg = self.day_eeg_records()
            if not day_eeg and not self.day_behavior_video_records():
                return
            menu = QMenu(self)
            sel_lbl = "Selection" if len(self._current_days) > 1 else "Day"
            if day_eeg:
                act_all = menu.addAction(f"Open All {sel_lbl} Sessions in Timeline ({len(day_eeg)})")
                act_all.triggered.connect(lambda _checked=False, recs=list(day_eeg): self._emit_open_sessions(recs, mode="append"))
                act_rep = menu.addAction(f"Replace Timeline with All {sel_lbl} Sessions ({len(day_eeg)})")
                act_rep.triggered.connect(lambda _checked=False, recs=list(day_eeg): self._emit_open_sessions(recs, mode="replace"))
            self._add_behavior_actions(menu, None)
            menu.exec_(self.records_list.mapToGlobal(pos))
            return
        if not item.isSelected():
            self.records_list.clearSelection()
            item.setSelected(True)
            self.records_list.setCurrentItem(item)
        payload = item.data(Qt.UserRole)
        rec = payload if isinstance(payload, dict) else self.selected_record()
        if rec is None:
            return
        menu = self.build_context_menu_for_record(rec)
        menu.exec_(self.records_list.mapToGlobal(pos))


    def _reveal_record(self, rec: Optional[Dict[str, Any]]) -> None:
        if rec is None:
            return
        raw_path = rec.get("path") or rec.get("xdf_path") or rec.get("video_path")
        if not raw_path:
            QMessageBox.warning(self, "Reveal in Explorer", "Selected item has no file path.")
            return
        path = Path(str(raw_path))
        if not path.exists():
            QMessageBox.warning(self, "Reveal in Explorer", f"File not found on disk:\n{path}")
            return
        subprocess.run(["explorer", "/select,", str(path.resolve())], check=False)
        self.statusMessage.emit(f"Revealed: {path.name}", 3000)


    def _copy_record_path(self, rec: Optional[Dict[str, Any]]) -> None:
        if rec is None:
            return
        raw_path = rec.get("path") or rec.get("xdf_path") or rec.get("video_path")
        if not raw_path:
            return
        text = str(raw_path)
        QApplication.clipboard().setText(text)
        self.statusMessage.emit(f"Copied: {text}", 3000)


    def _show_source_folder(self, rec: Dict[str, Any]) -> None:
        raw_src = rec.get("source_root")
        if not raw_src:
            raw_path = rec.get("path") or rec.get("xdf_path") or rec.get("video_path")
            raw_src = str(Path(str(raw_path)).parent) if raw_path else None
        if not raw_src:
            return
        folder = Path(str(raw_src))
        if folder.exists():
            subprocess.run(["explorer", str(folder.resolve())], check=False)
            self.statusMessage.emit(f"Opened source folder: {folder}", 3000)
        else:
            QApplication.clipboard().setText(str(folder))
            QMessageBox.information(self, "Containing Source Folder", f"Source folder is currently offline (copied path to clipboard):\n{folder}")


def create_preview_day_detail() -> DayDetailPanel:
    panel = DayDetailPanel()
    panel.setStyleSheet(DesignTokens.app_stylesheet())
    panel.set_day_records(SAMPLE_ANCHOR_DAY, sample_day_records())
    if panel.records_list.count() > 0:
        panel.records_list.setCurrentRow(0)
    panel.resize(370, 760)
    return panel


if __name__ == "__main__":
    app = QApplication.instance() or QApplication(sys.argv)
    preview = create_preview_day_detail()
    preview.show()
    sys.exit(app.exec_())
