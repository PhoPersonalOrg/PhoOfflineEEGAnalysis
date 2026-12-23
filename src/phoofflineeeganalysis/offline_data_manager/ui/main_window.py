"""Primary desktop shell (Manager Home) for Pho Offline Data Manager."""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Union

import pandas as pd
from PyQt5.QtCore import QObject, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QDialog,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QWidget,
)

from phoofflineeeganalysis.offline_data_manager.app_paths import AppPaths
from phoofflineeeganalysis.offline_data_manager.media_catalog import local_sources_yaml_path, sources_yaml_available
from phoofflineeeganalysis.offline_data_manager.media_modalities import ALL_MODALITY_KEYS
from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService
from phoofflineeeganalysis.offline_data_manager.ui.design_tokens import DesignTokens
from phoofflineeeganalysis.offline_data_manager.ui.dialogs import (
    ComputationOptionsDialog,
    ConsolidateMediaDialog,
    ProcessSessionsDialog,
    SourcesPathsDialog,
)
from phoofflineeeganalysis.offline_data_manager.ui.widgets import (
    DayDetailPanel,
    JobLogPanel,
    LeftRailPanel,
    ManagerToolBar,
    MonthCalendarPanel,
)


class _CallableWorker(QObject):
    """Execute a background service callable on a ``QThread`` with progress signals."""

    progress = pyqtSignal(str)
    progress_detail = pyqtSignal(object)
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn: Callable[[Callable[..., None]], Any]):
        super().__init__()
        self._fn = fn
        self._last_progress_at: Optional[float] = None
        self._last_progress_key: Optional[str] = None
        self._pending_progress: Optional[tuple] = None


    def _flush_pending_progress(self) -> None:
        pending = self._pending_progress
        self._pending_progress = None
        if pending is None:
            return
        self.progress.emit(pending[0])
        self.progress_detail.emit(pending[1])


    def run(self) -> None:
        try:
            def _emit(message: str, *, current: Optional[int] = None, total: Optional[int] = None, active_sessions: Optional[Sequence[str]] = None) -> None:
                text = str(message)
                detail: Dict[str, Any] = {"message": text}
                if current is not None:
                    detail["current"] = int(current)
                if total is not None:
                    detail["total"] = int(total)
                if active_sessions is not None:
                    detail["active_sessions"] = [str(s) for s in active_sessions]
                # Collapse "frame 12/1000" style repeats so the log does not flood the UI thread.
                key = re.sub(r"\d+", "#", text)
                now = time.monotonic()
                same_phase = key == self._last_progress_key
                if same_phase and self._last_progress_at is not None and (now - self._last_progress_at) < 0.12:
                    self._pending_progress = (text, detail)
                    return
                if self._pending_progress is not None and self._pending_progress[0] != text:
                    self._flush_pending_progress()
                self._last_progress_key = key
                self._last_progress_at = now
                self._pending_progress = None
                self.progress.emit(text)
                self.progress_detail.emit(detail)

            result = self._fn(_emit)
            self._flush_pending_progress()
            self.finished.emit(result)
        except Exception:
            self.failed.emit(traceback.format_exc())


class _CatalogRefreshBridge(QObject):
    """Lives on the GUI thread and queues catalog snapshots onto the refresh worker."""

    submit = pyqtSignal(object)


class _CatalogRefreshWorker(QObject):
    """Build calendar/day snapshots off the GUI thread so compute and discover keep the window live."""

    ready = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(self, service: OfflineDataManagerService):
        super().__init__()
        self._service = service


    def run_spec(self, spec: object) -> None:
        if not isinstance(spec, dict):
            return
        token = int(spec.get("token") or 0)
        try:
            time.sleep(0)
            filters = spec.get("filters")
            days = list(spec.get("days") or [])
            include_coverage = bool(spec.get("include_coverage"))
            include_media_results = bool(spec.get("include_media_results"))
            payload = self._service.calendar_payload(modality_filters=filters, build_datasource=True)
            records = self._service.records_for_days(
                days,
                modality_filters=filters,
                include_coverage=include_coverage,
                include_media_results=include_media_results,
                calendar_frames=payload,
            )
            stats = self._service.stats() if spec.get("include_stats") else None
            sessions_df = payload.get("sessions_df")
            computing_names: List[str] = []
            if sessions_df is not None and len(sessions_df) > 0 and "status" in sessions_df.columns and "xdf_filename" in sessions_df.columns:
                computing = sessions_df.loc[sessions_df["status"].astype(str).str.lower() == "computing", "xdf_filename"]
                computing_names = [str(name) for name in computing.tolist() if name]
            time.sleep(0)
            self.ready.emit(
                token,
                {
                    "filters": set(filters) if isinstance(filters, (set, list, tuple)) else set(),
                    "days": days,
                    "payload": payload,
                    "records": records,
                    "stats": stats,
                    "computing_names": computing_names,
                    "include_coverage": include_coverage,
                    "include_stats": bool(spec.get("include_stats")),
                },
            )
        except Exception:
            self.failed.emit(token, traceback.format_exc())


class _TimelineHandoffWorker(QObject):
    """Run the blocking timeline socket/spawn handoff off the manager GUI thread."""

    finished = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, fn: Callable[[], str]):
        super().__init__()
        self._fn = fn


    def run(self) -> None:
        try:
            self.finished.emit(self._fn())
        except Exception as exc:
            self.failed.emit(str(exc))


def _day_key(day: datetime) -> str:
    return day.strftime("%Y-%m-%d")


def _record_identity_from_record(record: Dict[str, Any]) -> str:
    return str(record.get("path") or record.get("xdf_path") or record.get("video_path") or record.get("filename") or "")


def _catalog_view_fingerprint(filters: Set[str], days: Sequence[datetime], payload: Dict[str, Any]) -> tuple:
    """Cheap identity for a painted catalog view, used to skip redundant widget rebuilds."""
    sessions = payload.get("sessions_df")
    media = payload.get("media_df")

    def _pairs(df: Any, key_col: str, val_col: str) -> tuple:
        if df is None or len(df) == 0 or key_col not in getattr(df, "columns", []):
            return ()
        return tuple(zip(df[key_col].astype(str).tolist(), df[val_col].astype(str).tolist()))

    return (
        tuple(sorted(str(item) for item in filters)),
        tuple(_day_key(day) for day in days),
        _pairs(sessions, "xdf_path", "status"),
        _pairs(media, "video_path", "category"),
        0 if media is None else len(media),
    )


_APP_ICON_DIR = Path(__file__).resolve().parent / "resources"


def load_app_icon() -> QIcon:
    """Return the bundled Pho Offline Data Manager icon, or a null icon if absent."""
    names = ("pho_offline_data_manager.ico", "pho_offline_data_manager.png") if sys.platform == "win32" else ("pho_offline_data_manager.png", "pho_offline_data_manager.ico")
    for name in names:
        path = _APP_ICON_DIR / name
        if path.is_file():
            return QIcon(str(path))
    ## END for name in names...

    return QIcon()


class PhoOfflineDataManagerWindow(QMainWindow):
    """Three-column Manager Home window backed exclusively by ``OfflineDataManagerService``."""

    def __init__(self, service: Optional[OfflineDataManagerService] = None, *, paths: Optional[AppPaths] = None, auto_select_latest_day: bool = True, parent: Optional[QWidget] = None):
        super().__init__(parent=parent)
        self.service: OfflineDataManagerService = service if service is not None else OfflineDataManagerService(paths=paths)
        self.setWindowTitle("Pho Offline Data Manager")
        icon = load_app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.resize(1440, 900)
        self.setFont(DesignTokens.ui_font(10))
        app = QApplication.instance()
        if app is not None:
            DesignTokens.apply_dark_palette(app)
        DesignTokens.apply_dark_palette(self)
        self.setStyleSheet(DesignTokens.app_stylesheet(restyle_every_widget=False))

        self._active_thread: Optional[QThread] = None
        self._active_worker: Optional[_CallableWorker] = None
        self._cancel_event: Optional[threading.Event] = None
        self._last_job_cancelled: bool = False
        self._job_cancelable: bool = False
        self._job_name: str = ""
        self._allow_compute_enqueue: bool = False
        self._compute_queue: List[Dict[str, Any]] = []
        self._active_compute_keys: Set[str] = set()
        self._menu_job_actions: List[QAction] = []
        self._active_modality_filters: Set[str] = set(ALL_MODALITY_KEYS)
        self._did_initial_day_jump: bool = not auto_select_latest_day
        self._catalog_refresh_thread: Optional[QThread] = None
        self._catalog_refresh_worker: Optional[_CatalogRefreshWorker] = None
        self._catalog_refresh_bridge: Optional[_CatalogRefreshBridge] = None
        self._catalog_refresh_token: int = 0
        self._catalog_refresh_busy: bool = False
        self._catalog_refresh_queued: Optional[Dict[str, Any]] = None
        self._applied_catalog_fp: Optional[tuple] = None
        self._applied_catalog_detail: bool = False
        self._timeline_handoff_thread: Optional[QThread] = None
        self._timeline_handoff_worker: Optional[_TimelineHandoffWorker] = None
        self._timeline_handoff_records: List[Dict[str, Any]] = []
        self._timeline_handoff_mode: str = "append"

        self.toolbar = ManagerToolBar(parent=self)
        self.addToolBar(Qt.TopToolBarArea, self.toolbar)

        central = QWidget(self)
        central_lay = QHBoxLayout(central)
        central_lay.setContentsMargins(DesignTokens.Spacing.MD, DesignTokens.Spacing.MD, DesignTokens.Spacing.MD, DesignTokens.Spacing.MD)
        central_lay.setSpacing(0)

        self.main_splitter = QSplitter(Qt.Horizontal, central)
        self.left_rail = LeftRailPanel(parent=self.main_splitter)
        self.main_splitter.addWidget(self.left_rail)

        self.center_splitter = QSplitter(Qt.Vertical, self.main_splitter)
        self.calendar_panel = MonthCalendarPanel(parent=self.center_splitter, show_media_overlay=True)
        self.job_log_panel = JobLogPanel(parent=self.center_splitter)
        self.center_splitter.addWidget(self.calendar_panel)
        self.center_splitter.addWidget(self.job_log_panel)
        self.center_splitter.setStretchFactor(0, 4)
        self.center_splitter.setStretchFactor(1, 1)
        self.center_splitter.setSizes([640, 180])
        self.main_splitter.addWidget(self.center_splitter)

        self.day_detail_panel = DayDetailPanel(parent=self.main_splitter)
        self.main_splitter.addWidget(self.day_detail_panel)

        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setStretchFactor(2, 0)
        self.main_splitter.setSizes([250, 810, 360])

        central_lay.addWidget(self.main_splitter)
        self.setCentralWidget(central)

        self.job_progress_bar = self.job_log_panel.job_progress_bar
        self.job_progress_label = self.job_log_panel.job_progress_label
        self.btn_cancel_job = self.job_log_panel.btn_cancel_job
        self.job_log = self.job_log_panel.job_log

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(2000)
        self._poll_timer.timeout.connect(self._on_poll_catalog)

        self._build_menus()
        self._wire_signals()
        self.reload_catalogs()


    @property
    def paths(self) -> AppPaths:
        return self.service.paths


    @paths.setter
    def paths(self, value: AppPaths) -> None:
        self.service.paths = value


    def _build_menus(self) -> None:
        mb = self.menuBar()

        sessions_menu = mb.addMenu("&Sessions")
        self.action_discover_sessions = QAction("Discover / Refresh Catalog", self)
        self.action_discover_sessions.triggered.connect(self.on_discover_sessions)
        sessions_menu.addAction(self.action_discover_sessions)

        self.action_enrich_streams = QAction("Inspect XDF Stream Chips", self)
        self.action_enrich_streams.triggered.connect(self.on_enrich_streams)
        sessions_menu.addAction(self.action_enrich_streams)

        self.action_process_sessions = QAction("Process Recent...", self)
        self.action_process_sessions.triggered.connect(self.on_process_sessions)
        sessions_menu.addAction(self.action_process_sessions)

        self.action_cancel_job = QAction("Cancel Running Job", self)
        self.action_cancel_job.setShortcut("Esc")
        self.action_cancel_job.setEnabled(False)
        self.action_cancel_job.triggered.connect(self.on_cancel_job)
        sessions_menu.addAction(self.action_cancel_job)

        sessions_menu.addSeparator()
        self.action_open_selected_timeline = QAction("Open Selected / Day Sessions in Timeline", self)
        self.action_open_selected_timeline.setShortcut("Ctrl+T")
        self.action_open_selected_timeline.triggered.connect(lambda: self._open_current_selection_or_day_in_timeline(mode="append"))
        sessions_menu.addAction(self.action_open_selected_timeline)

        self.action_replace_selected_timeline = QAction("Replace Timeline with Selected / Day Sessions", self)
        self.action_replace_selected_timeline.setShortcut("Ctrl+Shift+T")
        self.action_replace_selected_timeline.triggered.connect(lambda: self._open_current_selection_or_day_in_timeline(mode="replace"))
        sessions_menu.addAction(self.action_replace_selected_timeline)

        self.action_open_batch_lab = QAction("Open Selected / Day in Batch Analysis Lab", self)
        self.action_open_batch_lab.setShortcut("Ctrl+B")
        self.action_open_batch_lab.triggered.connect(self._open_current_selection_or_day_in_batch_lab)
        sessions_menu.addAction(self.action_open_batch_lab)

        sessions_menu.addSeparator()
        self.action_reload_catalogs = QAction("Reload Catalogs From Disk", self)
        self.action_reload_catalogs.triggered.connect(self.reload_catalogs)
        sessions_menu.addAction(self.action_reload_catalogs)

        media_menu = mb.addMenu("&Media")
        self.action_ingest_media = QAction("Ingest Media Metadata", self)
        self.action_ingest_media.triggered.connect(self.on_ingest_media)
        media_menu.addAction(self.action_ingest_media)

        self.action_duplicate_report = QAction("Duplicate Report", self)
        self.action_duplicate_report.triggered.connect(self.on_duplicate_report)
        media_menu.addAction(self.action_duplicate_report)

        self.action_consolidate_media = QAction("Consolidate Media...", self)
        self.action_consolidate_media.triggered.connect(self.on_consolidate_media)
        media_menu.addAction(self.action_consolidate_media)

        view_menu = mb.addMenu("&View")
        view_menu.addAction(self.toolbar.action_toggle_media_overlay)

        toggle_log_action = QAction("Collapse / Expand Job Log", self)
        toggle_log_action.triggered.connect(self.job_log_panel.toggle_collapsed)
        view_menu.addAction(toggle_log_action)

        clear_log_action = QAction("Clear Job Log", self)
        clear_log_action.triggered.connect(self.job_log_panel.clear_log)
        view_menu.addAction(clear_log_action)

        config_menu = mb.addMenu("&Config")
        self.action_sources_paths = QAction("Sources && Paths...", self)
        self.action_sources_paths.triggered.connect(self.on_edit_paths)
        config_menu.addAction(self.action_sources_paths)

        self._menu_job_actions = [
            self.action_discover_sessions,
            self.action_enrich_streams,
            self.action_process_sessions,
            self.action_ingest_media,
            self.action_duplicate_report,
            self.action_consolidate_media,
            self.action_sources_paths,
        ]


    def _wire_signals(self) -> None:
        self.toolbar.discoverRequested.connect(self.on_discover_sessions)
        self.toolbar.processRequested.connect(self.on_process_sessions)
        self.toolbar.ingestMediaRequested.connect(self.on_ingest_media)
        self.toolbar.duplicateReportRequested.connect(self.on_duplicate_report)
        self.toolbar.consolidateMediaRequested.connect(self.on_consolidate_media)
        self.toolbar.mediaOverlayToggled.connect(self._on_media_overlay_toggled)
        self.toolbar.sourcesPathsRequested.connect(self.on_edit_paths)

        self.left_rail.modalityFiltersChanged.connect(self._on_modality_filters_changed)
        self.left_rail.discoverRequested.connect(self.on_discover_sessions)
        self.left_rail.ingestMediaRequested.connect(self.on_ingest_media)
        self.left_rail.duplicateReportRequested.connect(self.on_duplicate_report)
        self.left_rail.processRequested.connect(self.on_process_sessions)
        self.left_rail.consolidateMediaRequested.connect(self.on_consolidate_media)
        self.left_rail.sourcesPathsRequested.connect(self.on_edit_paths)

        self.calendar_panel.daysSelected.connect(self._on_days_selected)
        self.day_detail_panel.computeSessionRequested.connect(self._on_compute_session_requested)
        self.day_detail_panel.openInTimelineRequested.connect(self._on_open_in_timeline)
        self.day_detail_panel.openSessionsInTimelineRequested.connect(self._on_open_sessions_in_timeline)
        self.day_detail_panel.openBatchLabRequested.connect(self._on_open_batch_lab)
        self.day_detail_panel.computeBehaviorRequested.connect(self._start_compute_behavior)
        self.day_detail_panel.computeInteractionRequested.connect(self._start_compute_interaction)
        self.day_detail_panel.computeScreenRequested.connect(self._start_compute_screen)
        self.day_detail_panel.computeEyeRequested.connect(self._start_compute_eye)
        self.day_detail_panel.statusMessage.connect(self.statusBar().showMessage)
        self.job_log_panel.cancelRequested.connect(self.on_cancel_job)
        self._batch_lab_window = None


    def log(self, message: str) -> None:
        self.job_log_panel.append_log(message)


    def _effective_filters(self) -> Set[str]:
        active = set(self._active_modality_filters)
        if not self.toolbar.action_toggle_media_overlay.isChecked():
            active = {"EEG"} if "EEG" in active else set()
        return active


    def reload_catalogs(self, *, refresh_routines: bool = True) -> None:
        """Reload SQLite catalogs via ``self.service`` and update stats, calendar, and Day Detail."""
        self._invalidate_catalog_refresh()
        if self._active_thread is not None:
            self._schedule_catalog_refresh(full=True)
            return
        self.service.reload(refresh_routines=refresh_routines)
        stats = self.service.stats()
        self.left_rail.update_stats(stats)
        n_sess = int(stats.get("total_sessions") or 0)
        n_media = int(stats.get("total_media") or 0)
        summary = f"Loaded {n_sess:,} session(s), {n_media:,} media"
        self.toolbar.set_summary_text(summary)
        self.statusBar().showMessage(summary, 4000)

        self._refresh_calendar_and_day(allow_initial_jump=(not self._did_initial_day_jump))
        self._did_initial_day_jump = True


    def _refresh_calendar_and_day(self, *, allow_initial_jump: bool = False) -> None:
        if self._active_thread is not None and not allow_initial_jump:
            self._schedule_catalog_refresh(full=False)
            return
        eff_filters = self._effective_filters()
        payload = self.service.calendar_payload(modality_filters=eff_filters, build_datasource=True)
        datasource = payload.get("datasource")
        if datasource is not None:
            self.calendar_panel.set_datasource(datasource)

        selected_days = self.calendar_panel.selected_days_utc()
        records = self.service.records_for_days(selected_days, modality_filters=eff_filters, calendar_frames=payload)
        if allow_initial_jump and not records:
            latest = self._find_latest_catalog_day(payload.get("sessions_df"), payload.get("media_df"))
            if latest is not None:
                self.calendar_panel.set_selected_day(latest)
                selected_days = self.calendar_panel.selected_days_utc()
                records = self.service.records_for_days(selected_days, modality_filters=eff_filters, calendar_frames=payload)
        self.day_detail_panel.set_day_records(days=selected_days, records=records)
        self._applied_catalog_fp = _catalog_view_fingerprint(eff_filters, selected_days, payload)
        self._applied_catalog_detail = True


    @staticmethod
    def _find_latest_catalog_day(sessions_df: Optional[pd.DataFrame], media_df: Optional[pd.DataFrame]) -> Optional[datetime]:
        candidates: List[pd.Timestamp] = []
        for df in (sessions_df, media_df):
            if df is not None and len(df) > 0 and "recording_day_date" in df.columns:
                col = pd.to_datetime(df["recording_day_date"], utc=True, errors="coerce").dropna()
                if len(col) > 0:
                    candidates.append(col.max())
        ## END for df in (sessions_df, media_df)...

        if not candidates:
            return None
        return max(candidates).to_pydatetime()


    def _on_modality_filters_changed(self, active: object) -> None:
        self._invalidate_catalog_refresh()
        if isinstance(active, set):
            self._active_modality_filters = set(active)
        self._refresh_calendar_and_day()


    def _on_media_overlay_toggled(self, enabled: bool) -> None:
        self._invalidate_catalog_refresh()
        self.calendar_panel.set_show_media_overlay(enabled)
        self._refresh_calendar_and_day()


    def _on_days_selected(self, days_utc: object) -> None:
        self._invalidate_catalog_refresh()
        if isinstance(days_utc, (list, tuple)) and days_utc:
            days = [d for d in days_utc if isinstance(d, datetime)]
        else:
            days = self.calendar_panel.selected_days_utc()
        if not days:
            days = [self.calendar_panel.selected_day_utc()]
        if self._active_thread is not None:
            self._schedule_catalog_refresh(full=False)
            return
        records = self.service.records_for_days(days, modality_filters=self._effective_filters())
        self.day_detail_panel.set_day_records(days=days, records=records)


    def _on_day_selected(self, day_utc: Optional[datetime]) -> None:
        self._invalidate_catalog_refresh()
        # Prefer multi-day signal; keep as fallback when only singular emit fires.
        days = self.calendar_panel.selected_days_utc()
        if not days:
            target = day_utc if day_utc is not None else self.calendar_panel.selected_day_utc()
            days = [target]
        if self._active_thread is not None:
            self._schedule_catalog_refresh(full=False)
            return
        records = self.service.records_for_days(days, modality_filters=self._effective_filters())
        self.day_detail_panel.set_day_records(days=days, records=records)


    def _open_current_selection_or_day_in_timeline(self, mode: str = "append") -> None:
        target = self.day_detail_panel.selected_eeg_records() or self.day_detail_panel.day_eeg_records()
        if not target:
            QMessageBox.information(self, "Open in Timeline", "No EEG .xdf sessions are available on the selected day.")
            return
        self._on_open_sessions_in_timeline(target, mode=mode)


    def _open_current_selection_or_day_in_batch_lab(self) -> None:
        target = self.day_detail_panel.selected_eeg_records() or self.day_detail_panel.day_eeg_records()
        if not target:
            QMessageBox.information(self, "Batch Analysis Lab", "No EEG .xdf sessions are available on the selected day.")
            return
        self._on_open_batch_lab(target)


    def _on_open_batch_lab(self, records: List[Dict[str, Any]]) -> None:
        if not records:
            return
        try:
            from phoofflineeeganalysis.batch_lab.ui.batch_lab_window import open_batch_lab

            self._batch_lab_window = open_batch_lab(self.service, records, parent=self)
            n = len(records)
            self.statusBar().showMessage(f"Opened Batch Analysis Lab with {n} session(s)", 5000)
        except Exception as exc:
            QMessageBox.warning(self, "Batch Analysis Lab", str(exc))


    def _on_open_sessions_in_timeline(self, records: List[Dict[str, Any]], mode: str = "append") -> None:
        if not records:
            return
        if self._timeline_handoff_thread is not None:
            self.statusBar().showMessage("Opening timeline…")
            return
        self.statusBar().showMessage("Opening timeline…")
        snapshot = [dict(record) if isinstance(record, dict) else record for record in records]
        self._timeline_handoff_records = snapshot
        self._timeline_handoff_mode = str(mode or "append")
        worker = _TimelineHandoffWorker(lambda: self.service.open_sessions_in_timeline(snapshot, mode=self._timeline_handoff_mode))
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_timeline_handoff_finished)
        worker.failed.connect(self._on_timeline_handoff_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._clear_timeline_handoff)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._timeline_handoff_thread = thread
        self._timeline_handoff_worker = worker
        thread.start()


    def _on_timeline_handoff_finished(self, result: str) -> None:
        records = list(self._timeline_handoff_records)
        mode = self._timeline_handoff_mode
        n = len(records)
        if n == 0:
            return
        desc = (records[0].get("filename") or "session.xdf") if n == 1 and isinstance(records[0], dict) else f"{n} EEG sessions"
        any_cached = any(str(r.get("status") or "").lower() in ("computed", "exported") for r in records if isinstance(r, dict))
        skip_bundles = any(isinstance(r, dict) and r.get("prefer_cached_bundles") is False for r in records)
        notes: List[str] = []
        if skip_bundles:
            notes.append("no pyramid bundles")
        elif any_cached:
            notes.append("prefer cached spectrograms")
        cache_note = f" ({'; '.join(notes)})" if notes else ""
        verb = "Replaced running timeline with" if str(mode).lower() == "replace" else "Merged/focused in running timeline:"
        if result == "ipc":
            self.statusBar().showMessage(f"{verb} {desc}{cache_note}", 5000)
        elif result == "ipc_error":
            QMessageBox.warning(self, "Open in Timeline", f"Running timeline rejected session handoff for:\n{desc}")
        else:
            self.statusBar().showMessage(f"Started offline timeline for: {desc}{cache_note}", 5000)


    def _on_timeline_handoff_failed(self, message: str) -> None:
        QMessageBox.warning(self, "Open in Timeline", message)


    def _clear_timeline_handoff(self) -> None:
        self._timeline_handoff_thread = None
        self._timeline_handoff_worker = None


    def _on_open_in_timeline(self, record: Dict[str, Any]) -> None:
        self._on_open_sessions_in_timeline([record], mode="append")


    def _set_job_running(self, running: bool, label: str = "", *, allow_compute_enqueue: bool = False) -> None:
        self._allow_compute_enqueue = bool(running and allow_compute_enqueue)
        self.toolbar.set_job_running(running)
        self.left_rail.set_job_running(running)
        self.day_detail_panel.set_job_running(running, allow_compute_enqueue=self._allow_compute_enqueue)
        for act in self._menu_job_actions:
            act.setEnabled(not running)
        ## END for act in self._menu_job_actions...

        cancel_enabled = running and self._job_cancelable
        self.btn_cancel_job.setEnabled(cancel_enabled)
        self.action_cancel_job.setEnabled(cancel_enabled)
        if running:
            self._job_name = label or self._job_name
            self.job_progress_bar.setMaximum(0)
            self.job_progress_bar.setValue(0)
            self.job_progress_bar.setFormat("%p% — working...")
            queue_bit = f" (+{len(self._compute_queue)} queued)" if self._compute_queue else ""
            self.job_progress_label.setText(f"Running: {label}{queue_bit}..." if label else "Running...")
            self.statusBar().showMessage(f"Running: {label}...")
        else:
            self.job_progress_bar.setMaximum(1)
            self.job_progress_bar.setValue(1 if label else 0)
            self.job_progress_bar.setFormat("Idle" if not label else "Done")
            self.job_progress_label.setText(label if label else "No job running.")
            if label:
                self.statusBar().showMessage(label, 5000)
            self._job_name = ""


    def _on_progress_detail(self, detail: object) -> None:
        if not isinstance(detail, dict):
            return
        current = detail.get("current")
        total = detail.get("total")
        active = detail.get("active_sessions") or []
        message = str(detail.get("message") or "")

        if isinstance(total, int) and total > 0 and isinstance(current, int):
            self.job_progress_bar.setMaximum(total)
            self.job_progress_bar.setValue(max(0, min(current, total)))
            self.job_progress_bar.setFormat("%v/%m sessions (%p%)")
        elif isinstance(total, int) and total == 0:
            self.job_progress_bar.setMaximum(1)
            self.job_progress_bar.setValue(1)
            self.job_progress_bar.setFormat("No sessions")

        active_txt = ", ".join(active) if active else "(none)"
        parts: List[str] = []
        if self._job_name:
            parts.append(self._job_name)
        if isinstance(current, int) and isinstance(total, int) and total > 0:
            parts.append(f"{current}/{total} done")
        parts.append(f"active: {active_txt}")
        if message and message not in parts:
            parts.append(message)
        self.job_progress_label.setText(" — ".join(parts))


    def on_cancel_job(self) -> None:
        if self._cancel_event is None or self._active_thread is None:
            return
        if self._cancel_event.is_set():
            self.log("Cancel already requested; waiting for in-flight work to finish...")
            return
        self._cancel_event.set()
        self.btn_cancel_job.setEnabled(False)
        self.btn_cancel_job.setText("Cancelling...")
        self.log(f"Cancel requested for job: {self._job_name or '(unnamed)'}")
        self.job_progress_label.setText(f"Cancelling {self._job_name or 'job'}… in-flight session(s) will finish, pending skipped.")
        self.statusBar().showMessage("Cancelling job...")


    def _invalidate_catalog_refresh(self) -> None:
        self._catalog_refresh_token += 1
        self._catalog_refresh_queued = None


    def _ensure_catalog_refresh_thread(self) -> None:
        if self._catalog_refresh_thread is not None:
            return
        thread = QThread(self)
        worker = _CatalogRefreshWorker(self.service)
        worker.moveToThread(thread)
        bridge = _CatalogRefreshBridge()
        bridge.submit.connect(worker.run_spec, Qt.QueuedConnection)
        worker.ready.connect(self._on_catalog_refresh_ready)
        worker.failed.connect(self._on_catalog_refresh_failed)
        self._catalog_refresh_thread = thread
        self._catalog_refresh_worker = worker
        self._catalog_refresh_bridge = bridge
        thread.start()


    def _schedule_catalog_refresh(self, *, full: bool) -> None:
        """Reload the calendar and day list off the GUI thread."""
        self._ensure_catalog_refresh_thread()
        self._catalog_refresh_token += 1
        spec = {
            "token": self._catalog_refresh_token,
            "days": list(self.calendar_panel.selected_days_utc()),
            "filters": set(self._effective_filters()),
            "include_coverage": bool(full),
            "include_media_results": bool(full),
            "include_stats": bool(full),
        }
        if self._catalog_refresh_busy:
            self._catalog_refresh_queued = spec
            return
        self._catalog_refresh_busy = True
        bridge = self._catalog_refresh_bridge
        if bridge is not None:
            bridge.submit.emit(spec)


    def _pump_catalog_refresh_queue(self) -> None:
        spec = self._catalog_refresh_queued
        self._catalog_refresh_queued = None
        if spec is None or self._catalog_refresh_bridge is None:
            return
        spec["token"] = self._catalog_refresh_token
        spec["days"] = list(self.calendar_panel.selected_days_utc())
        spec["filters"] = set(self._effective_filters())
        self._catalog_refresh_busy = True
        self._catalog_refresh_bridge.submit.emit(spec)


    def _merge_prior_record_details(self, records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        prior: Dict[str, Dict[str, Any]] = {}
        for rec in self.day_detail_panel._all_records:
            key = _record_identity_from_record(rec)
            if key:
                prior[key] = rec
        ## END for rec in self.day_detail_panel._all_records...

        if not prior:
            return records
        for rec in records:
            old = prior.get(_record_identity_from_record(rec))
            if old is None:
                continue
            if not rec.get("coverage_label") and old.get("coverage_label"):
                rec["coverage_label"] = old.get("coverage_label")
                rec["missing_computations"] = list(old.get("missing_computations") or [])
                rec["stale_computations"] = list(old.get("stale_computations") or [])
                rec["computation_coverage"] = old.get("computation_coverage") or {}
            if rec.get("behavior_status") is None and old.get("behavior_status"):
                rec["behavior_status"] = old.get("behavior_status")
            if rec.get("interaction_status") is None and old.get("interaction_status"):
                rec["interaction_status"] = old.get("interaction_status")
            if rec.get("screen_status") is None and old.get("screen_status"):
                rec["screen_status"] = old.get("screen_status")
            if rec.get("eye_status") is None and old.get("eye_status"):
                rec["eye_status"] = old.get("eye_status")
        ## END for rec in records...

        return records


    def _on_catalog_refresh_ready(self, token: int, snap: object) -> None:
        self._catalog_refresh_busy = False
        if token != self._catalog_refresh_token or not isinstance(snap, dict):
            self._pump_catalog_refresh_queue()
            return
        current_days = self.calendar_panel.selected_days_utc()
        requested = snap.get("days") or []
        if [_day_key(day) for day in current_days] != [_day_key(day) for day in requested if isinstance(day, datetime)]:
            self._pump_catalog_refresh_queue()
            return
        payload = snap.get("payload") or {}
        filters = snap.get("filters") or set()
        include_coverage = bool(snap.get("include_coverage"))
        fingerprint = _catalog_view_fingerprint(set(filters), current_days, payload)
        needs_detail = include_coverage and not self._applied_catalog_detail
        if fingerprint != self._applied_catalog_fp or needs_detail:
            datasource = payload.get("datasource")
            if datasource is not None:
                self.calendar_panel.set_datasource(datasource)
            records = list(snap.get("records") or [])
            if not include_coverage:
                records = self._merge_prior_record_details(records)
            self.day_detail_panel.set_day_records(days=current_days, records=records)
            self._applied_catalog_fp = fingerprint
            self._applied_catalog_detail = include_coverage or self._applied_catalog_detail
        stats = snap.get("stats")
        if isinstance(stats, dict):
            self.left_rail.update_stats(stats)
            n_sess = int(stats.get("total_sessions") or 0)
            n_media = int(stats.get("total_media") or 0)
            summary = f"Loaded {n_sess:,} session(s), {n_media:,} media"
            self.toolbar.set_summary_text(summary)
        names = snap.get("computing_names") or []
        if names and self._active_thread is not None:
            done_hint = self.job_progress_bar.value()
            total_hint = self.job_progress_bar.maximum()
            progress_bit = f"{done_hint}/{total_hint} done — " if total_hint > 0 else ""
            self.job_progress_label.setText(f"{self._job_name}: {progress_bit}computing: {', '.join(names)}")
        self._pump_catalog_refresh_queue()


    def _on_catalog_refresh_failed(self, token: int, err: str) -> None:
        self._catalog_refresh_busy = False
        self._pump_catalog_refresh_queue()
        if token != self._catalog_refresh_token:
            return
        last = err.splitlines()[-1] if err else "unknown error"
        self.log(f"Catalog refresh failed: {last}")


    def _on_poll_catalog(self) -> None:
        if self._active_thread is None:
            self._poll_timer.stop()
            return
        self._schedule_catalog_refresh(full=False)


    def _run_job(self, name: str, fn: Callable[[Callable[..., None]], Any], on_success: Callable[[Any], None], poll_catalog: bool = False, cancelable: bool = False, *, allow_compute_enqueue: bool = False) -> None:
        if self._active_thread is not None:
            QMessageBox.information(self, "Job In Progress", "Another background job is currently running. Wait for it to finish.")
            return

        self.log(f"Started: {name}")
        self._cancel_event = threading.Event()
        self._job_cancelable = bool(cancelable)
        self.btn_cancel_job.setText("Cancel")
        self._set_job_running(True, name, allow_compute_enqueue=allow_compute_enqueue)

        thread = QThread(self)
        worker = _CallableWorker(fn)
        worker.moveToThread(thread)

        def _cleanup() -> None:
            if poll_catalog:
                self._poll_timer.stop()
            self._active_thread = None
            self._active_worker = None
            self._cancel_event = None
            self._job_cancelable = False
            self.btn_cancel_job.setText("Cancel")
            # quit() returns to the event loop immediately. Waiting here froze the window
            # for up to 5s at the end of every job.
            thread.quit()
            thread.finished.connect(thread.deleteLater)
            worker.deleteLater()

        def _handle_finished(result: Any) -> None:
            self._last_job_cancelled = bool(cancelable and self._cancel_event is not None and self._cancel_event.is_set())
            _cleanup()
            try:
                on_success(result)
            finally:
                suffix = "Cancelled" if self._last_job_cancelled else "Finished"
                self._set_job_running(False, f"{suffix}: {name}")

        def _handle_failed(err_tb: str) -> None:
            self._last_job_cancelled = False
            self._compute_queue.clear()
            self._active_compute_keys.clear()
            _cleanup()
            self.log(f"FAILED ({name}):\n{err_tb}")
            self._set_job_running(False, f"Failed: {name}")
            QMessageBox.warning(self, f"{name} Failed", err_tb.splitlines()[-1] if err_tb else "Unknown error")

        worker.progress.connect(self.log)
        worker.progress_detail.connect(self._on_progress_detail)
        worker.finished.connect(_handle_finished)
        worker.failed.connect(_handle_failed)
        thread.started.connect(worker.run)

        self._active_thread = thread
        self._active_worker = worker
        if poll_catalog:
            self._poll_timer.start()
        thread.start()


    def on_discover_sessions(self) -> None:
        dirs = self.paths.existing_lab_recorder_dirs()
        if not dirs:
            QMessageBox.warning(self, "Discover Sessions", "No existing LabRecorder directories configured.\nOpen Sources & Paths... to add recording directories.")
            return

        def _work(progress: Callable[..., None]) -> int:
            return self.service.discover_sessions(dirs=dirs, progress=progress)

        def _done(n_upserted: int) -> None:
            self.log(f"Discovered/upserted {n_upserted} session(s) into {self.service.session_catalog.db_path.as_posix()}")
            self._schedule_catalog_refresh(full=True)

        self._run_job("Discover Sessions", _work, _done)


    def on_enrich_streams(self) -> None:
        def _work(progress: Callable[..., None]) -> int:
            return self.service.enrich_session_streams(progress=progress)

        def _done(n_enriched: int) -> None:
            self.log(f"Enriched XDF stream chips for {n_enriched} session(s).")
            self._schedule_catalog_refresh(full=True)

        self._run_job("Inspect XDF Stream Chips", _work, _done)


    @staticmethod
    def _normalize_compute_records(records_or_record: Union[Dict[str, Any], Sequence[Dict[str, Any]], None]) -> List[Dict[str, Any]]:
        if records_or_record is None:
            return []
        if isinstance(records_or_record, dict):
            items: Sequence[Any] = [records_or_record]
        else:
            items = records_or_record
        return [r for r in items if isinstance(r, dict) and r.get("kind") == "session"]


    def _on_compute_session_requested(self, records_or_record: Union[Dict[str, Any], Sequence[Dict[str, Any]]], open_options: bool) -> None:
        records = self._normalize_compute_records(records_or_record)
        if not records:
            return
        if open_options:
            self.on_open_compute_options(target_records=records)
        else:
            self._start_compute_sessions(records)


    def on_open_compute_options(self, target_record: Optional[Dict[str, Any]] = None, target_records: Optional[Sequence[Dict[str, Any]]] = None) -> None:
        records = self._normalize_compute_records(target_records if target_records is not None else target_record)
        dialog = ComputationOptionsDialog(options=self.service.get_compute_options(), target_records=records or None, parent=self)
        if dialog.exec_() != QDialog.Accepted:
            return
        updated = self.service.update_compute_options(dialog.get_options(), persist=True)
        self.log(
            f"Updated computation options: fif={updated.get('should_write_final_merged_eeg_fif')}, "
            f"cache={updated.get('use_computation_cache')}, mtime={updated.get('use_mtime_in_cache_key')}, "
            f"load_preprocessed={updated.get('should_load_preprocessed')}, workers={updated.get('absolute_max_workers')}"
        )
        self.statusBar().showMessage("Saved current computation options", 4000)
        if dialog.run_requested and records:
            self._start_compute_sessions(records)


    def _start_compute_single_session(self, record: Dict[str, Any]) -> None:
        self._start_compute_sessions([record])


    @staticmethod
    def _compute_record_key(record: Dict[str, Any]) -> Optional[str]:
        raw_path = record.get("xdf_path") or record.get("path")
        if not raw_path:
            return None
        try:
            return str(Path(str(raw_path)).resolve())
        except Exception:
            return str(raw_path)


    def _enqueue_compute_sessions(self, records: Sequence[Dict[str, Any]]) -> int:
        """Append unique, on-disk sessions to the compute queue. Returns number newly queued."""
        queued_keys = {self._compute_record_key(r) for r in self._compute_queue}
        queued_keys.discard(None)
        added = 0
        for rec in records:
            key = self._compute_record_key(rec)
            if not key or key in self._active_compute_keys or key in queued_keys:
                continue
            self._compute_queue.append(rec)
            queued_keys.add(key)
            added += 1
        ## END for rec in records...

        return added


    def _drain_compute_queue(self) -> None:
        """Start the next queued compute batch once the active job slot is free."""
        if self._active_thread is not None:
            return
        if self._last_job_cancelled:
            return
        if not self._compute_queue:
            return
        next_batch = list(self._compute_queue)
        self._compute_queue.clear()
        self._start_compute_sessions(next_batch)


    def _start_compute_sessions(self, records: Sequence[Dict[str, Any]]) -> None:
        records = self._normalize_compute_records(records)
        if not records:
            QMessageBox.warning(self, "Compute Session", "No .xdf sessions selected.")
            return
        missing: List[str] = []
        resolved: List[Dict[str, Any]] = []
        for rec in records:
            raw_path = rec.get("xdf_path") or rec.get("path")
            if not raw_path:
                missing.append(str(rec.get("filename") or "(unnamed)"))
                continue
            xdf_path = Path(str(raw_path))
            if not xdf_path.is_file():
                missing.append(xdf_path.name)
                continue
            resolved.append(rec)
        ## END for rec in records...

        if missing:
            QMessageBox.warning(self, "Compute Session", "XDF file(s) not found on disk:\n" + "\n".join(missing))
            return
        if not resolved:
            QMessageBox.warning(self, "Compute Session", "Selected .xdf session(s) have no file path.")
            return

        if self._active_thread is not None:
            if not self._allow_compute_enqueue:
                QMessageBox.information(self, "Job In Progress", "Another background job is currently running. Wait for it to finish.")
                return
            n_added = self._enqueue_compute_sessions(resolved)
            n_skipped = len(resolved) - n_added
            if n_added:
                self.log(f"Queued {n_added} session(s) for compute after the current job ({len(self._compute_queue)} waiting).")
                self.statusBar().showMessage(f"Queued {n_added} session(s) ({len(self._compute_queue)} waiting)", 4000)
                queue_bit = f" (+{len(self._compute_queue)} queued)"
                if self._job_name:
                    self.job_progress_label.setText(f"Running: {self._job_name}{queue_bit}...")
            elif n_skipped:
                self.log("Selected session(s) are already computing or queued; nothing new added.")
                self.statusBar().showMessage("Already computing or queued", 3000)
            return

        n = len(resolved)
        if n == 1:
            fname = resolved[0].get("filename") or Path(str(resolved[0].get("xdf_path") or resolved[0].get("path"))).name
            job_label = f"Compute {fname}"
            done_ok = f"Finished computing {fname}."
            done_cancel = f"Compute cancelled for {fname}."
        else:
            job_label = f"Compute {n} sessions"
            done_ok = f"Finished computing {n} sessions."
            done_cancel = f"Compute cancelled for {n} sessions."

        self._active_compute_keys = {k for k in (self._compute_record_key(r) for r in resolved) if k}

        def _work(progress: Callable[..., None]) -> Any:
            return self.service.compute_sessions(resolved, progress=progress, cancel_event=self._cancel_event)

        def _done(_result: Any) -> None:
            self._active_compute_keys.clear()
            if self._last_job_cancelled:
                n_dropped = len(self._compute_queue)
                self._compute_queue.clear()
                self.log(done_cancel)
                if n_dropped:
                    self.log(f"Dropped {n_dropped} queued compute session(s) after cancel.")
            else:
                self.log(done_ok)
            self._schedule_catalog_refresh(full=True)
            if not self._last_job_cancelled and self._compute_queue:
                QTimer.singleShot(0, self._drain_compute_queue)

        self._run_job(job_label, _work, _done, poll_catalog=True, cancelable=True, allow_compute_enqueue=True)


    def _start_compute_behavior(self, records: Sequence[Dict[str, Any]], force: bool = False) -> None:
        """Run behavior feature extraction + day detection for webcam video records on the background job slot."""
        videos = [r for r in (records or []) if isinstance(r, dict) and (r.get("video_path") or r.get("path"))]
        if not videos:
            QMessageBox.warning(self, "Compute Behavior", "No webcam videos selected.")
            return
        if self._active_thread is not None:
            QMessageBox.information(self, "Job In Progress", "Another background job is currently running. Wait for it to finish.")
            return
        n = len(videos)
        job_label = f"Behavior {videos[0].get('filename') or 'video'}" if n == 1 else f"Behavior {n} videos"

        def _work(progress: Callable[..., None]) -> Any:
            from phoofflineeeganalysis.behavior_video.pipeline import BehaviorCancelled

            try:
                return self.service.compute_behavior_videos(videos, progress=progress, cancel_event=self._cancel_event, force=bool(force))
            except BehaviorCancelled:
                return None

        def _done(result: Any) -> None:
            if self._last_job_cancelled or result is None:
                self.log(f"Behavior compute cancelled ({n} video(s)).")
            else:
                n_failed = int(result.get("n_failed") or 0)
                self.log(f"Behavior compute finished: {n} video(s), {n_failed} failed, {result.get('n_intervals', 0)} interval(s) across {len(result.get('days') or {})} day(s).")
                for day, day_res in (result.get("days") or {}).items():
                    summary = getattr(day_res, "summary", {}) or {}
                    self.log(f"  {day}: {getattr(day_res, 'status', '?')} labels={summary.get('label_counts', {})} present_frac={summary.get('present_frac')}")
                ## END for day, day_res in (result.get("days") or {}).items()...

            self._schedule_catalog_refresh(full=True)

        self._run_job(job_label, _work, _done, cancelable=True)


    def _start_compute_interaction(self, records: Sequence[Dict[str, Any]], force: bool = False) -> None:
        """Run interaction-event detectors for selected JSONL logs on the background job slot."""
        logs = [r for r in (records or []) if isinstance(r, dict) and (r.get("video_path") or r.get("path"))]
        if not logs:
            QMessageBox.warning(self, "Compute Interaction", "No interaction logs selected.")
            return
        if self._active_thread is not None:
            QMessageBox.information(self, "Job In Progress", "Another background job is currently running. Wait for it to finish.")
            return
        n = len(logs)
        job_label = f"Interaction {logs[0].get('filename') or 'log'}" if n == 1 else f"Interaction {n} logs"

        def _work(progress: Callable[..., None]) -> Any:
            from phoofflineeeganalysis.interaction_events.pipeline import InteractionCancelled

            try:
                return self.service.compute_interaction_logs(logs, progress=progress, cancel_event=self._cancel_event, force=bool(force))
            except InteractionCancelled:
                return None

        def _done(result: Any) -> None:
            if self._last_job_cancelled or result is None:
                self.log(f"Interaction compute cancelled ({n} log(s)).")
            else:
                n_intervals = sum(len(getattr(day_res, "intervals", [])) for day_res in (result or {}).values())
                self.log(f"Interaction compute finished: {n} log(s), {n_intervals} interval(s) across {len(result or {})} day(s).")
                for day, day_res in (result or {}).items():
                    self.log(f"  {day}: {getattr(day_res, 'status', '?')} events={getattr(day_res, 'n_events', 0)} intervals={len(getattr(day_res, 'intervals', []))}")
                ## END for day, day_res in (result or {}).items()...

            self._schedule_catalog_refresh(full=True)

        self._run_job(job_label, _work, _done, cancelable=True)


    def _start_compute_screen(self, records: Sequence[Dict[str, Any]], force: bool = False) -> None:
        """Run desktop screen-recording analysis for selected ddagrab MKV records on the background job slot."""
        videos = [r for r in (records or []) if isinstance(r, dict) and (r.get("video_path") or r.get("path"))]
        if not videos:
            QMessageBox.warning(self, "Compute Screen", "No desktop videos selected.")
            return
        if self._active_thread is not None:
            QMessageBox.information(self, "Job In Progress", "Another background job is currently running. Wait for it to finish.")
            return
        n = len(videos)
        job_label = f"Screen {videos[0].get('filename') or 'video'}" if n == 1 else f"Screen {n} videos"

        def _work(progress: Callable[..., None]) -> Any:
            from phoofflineeeganalysis.screen_recording.pipeline import ScreenCancelled

            try:
                return self.service.compute_screen_videos(videos, progress=progress, cancel_event=self._cancel_event, force=bool(force))
            except ScreenCancelled:
                return None

        def _done(result: Any) -> None:
            if self._last_job_cancelled or result is None:
                self.log(f"Screen compute cancelled ({n} video(s)).")
            else:
                n_intervals = sum(len(getattr(day_res, "intervals", [])) for day_res in (result or {}).values())
                self.log(f"Screen compute finished: {n} video(s), {n_intervals} interval(s) across {len(result or {})} day(s).")
                for day, day_res in (result or {}).items():
                    self.log(f"  {day}: {getattr(day_res, 'status', '?')} videos={getattr(day_res, 'n_videos', 0)} intervals={len(getattr(day_res, 'intervals', []))}")
                ## END for day, day_res in (result or {}).items()...

            self._schedule_catalog_refresh(full=True)

        self._run_job(job_label, _work, _done, cancelable=True)


    def _start_compute_eye(self, records: Sequence[Dict[str, Any]], force: bool = False) -> None:
        """Run eye-tracking / pupillometry for selected EyeRecordings videos on the background job slot."""
        videos = [r for r in (records or []) if isinstance(r, dict) and (r.get("video_path") or r.get("path"))]
        if not videos:
            QMessageBox.warning(self, "Compute Eye", "No eye videos selected.")
            return
        if self._active_thread is not None:
            QMessageBox.information(self, "Job In Progress", "Another background job is currently running. Wait for it to finish.")
            return
        n = len(videos)
        job_label = f"Eye {videos[0].get('filename') or 'video'}" if n == 1 else f"Eye {n} videos"

        def _work(progress: Callable[..., None]) -> Any:
            from phoofflineeeganalysis.eye_video.pipeline import EyeCancelled

            try:
                return self.service.compute_eye_videos(videos, progress=progress, cancel_event=self._cancel_event, force=bool(force))
            except EyeCancelled:
                return None

        def _done(result: Any) -> None:
            if self._last_job_cancelled or result is None:
                self.log(f"Eye compute cancelled ({n} video(s)).")
            else:
                n_failed = int(result.get("n_failed") or 0)
                self.log(f"Eye compute finished: {n} video(s), {n_failed} failed, {result.get('n_intervals', 0)} interval(s) across {len(result.get('days') or {})} day(s).")
                for day, day_res in (result.get("days") or {}).items():
                    self.log(f"  {day}: {getattr(day_res, 'status', '?')} videos={getattr(day_res, 'n_videos', 0)} intervals={len(getattr(day_res, 'intervals', []))}")
                ## END for day, day_res in (result.get("days") or {}).items()...

            self._schedule_catalog_refresh(full=True)

        self._run_job(job_label, _work, _done, cancelable=True)


    def on_process_sessions(self) -> None:
        sess_df = self.service.session_catalog.load_sessions_dataframe()
        fnames = sess_df["xdf_filename"].dropna().astype(str).tolist() if len(sess_df) > 0 and "xdf_filename" in sess_df.columns else []
        dialog = ProcessSessionsDialog(self.paths.process_defaults, available_filenames=fnames, parent=self)
        if dialog.exec_() != QDialog.Accepted:
            return
        params = dialog.get_params()
        self.service.update_compute_options(params, persist=True)

        def _work(progress: Callable[..., None]) -> Any:
            return self.service.process_sessions(progress=progress, cancel_event=self._cancel_event, **params)

        def _done(_result: Any) -> None:
            self.log("EEG processing cancelled." if self._last_job_cancelled else "EEG processing finished.")
            self._schedule_catalog_refresh(full=True)

        self._run_job("Process EEG Sessions", _work, _done, poll_catalog=True, cancelable=True)


    def on_ingest_media(self) -> None:
        sources_yaml = self.paths.media_sources_yaml
        if not sources_yaml_available(sources_yaml):
            QMessageBox.warning(self, "Ingest Media Metadata", f"Media sources YAML not found:\n{sources_yaml}")
            return

        def _work(progress: Callable[..., None]) -> Dict[str, Any]:
            return self.service.ingest_media(sources=sources_yaml, progress=progress)

        def _done(res: Dict[str, Any]) -> None:
            counts = res["counts"]
            dedupe = res["dedupe"]
            self.log(
                f"Media ingest: sources={counts['sources']} found={counts['found']} upserted={counts['upserted']} "
                f"(video={counts.get('upserted_video', 0)}, screenshots={counts.get('upserted_screenshot', 0)}, audio={counts.get('upserted_audio', 0)}) "
                f"skipped_incomplete={counts['skipped_incomplete']} missing_roots={counts['skipped_missing_roots']}; "
                f"dedupe groups={dedupe['groups']} duplicate_rows={dedupe['duplicate_rows']}"
            )
            self._schedule_catalog_refresh(full=True)

        self._run_job("Ingest Media Metadata", _work, _done)


    def on_duplicate_report(self) -> None:
        def _work(_progress: Callable[..., None]) -> Dict[str, Any]:
            return self.service.duplicate_report()

        def _done(summary: Dict[str, Any]) -> None:
            self.log(f"Duplicate report: total={summary['total']} canonical={summary['canonical']} duplicates={summary['duplicates']} groups={summary['groups']}")
            for line in summary["lines"][:50]:
                self.log(line)
            ## END for line in summary["lines"][:50]...

            if len(summary["lines"]) > 50:
                self.log(f"  ... ({len(summary['lines']) - 50} more lines; use `pho-video-catalog report --csv ...` for full export)")

        self._run_job("Duplicate Report", _work, _done)


    def on_consolidate_media(self) -> None:
        _specs, default_dest = self.service.load_media_source_specs()
        canon_count = int(self.service.stats().get("total_media") or 0)
        dialog = ConsolidateMediaDialog(default_dest=default_dest, canonical_count=canon_count, parent=self)
        if dialog.exec_() != QDialog.Accepted:
            return
        params = dialog.get_params()
        if params["dest_root"] is None:
            QMessageBox.warning(self, "Consolidate Media", "Destination root cannot be empty.")
            return

        def _work(progress: Callable[..., None]) -> Dict[str, int]:
            return self.service.consolidate_media(dest_root=params["dest_root"], dry_run=params["dry_run"], progress=progress)

        def _done(result: Dict[str, int]) -> None:
            self.log(
                f"Consolidate (dry_run={params['dry_run']}): planned={result['planned']} "
                f"copied={result['copied']} skipped={result['skipped']} failed={result['failed']}"
            )
            self._schedule_catalog_refresh(full=True)

        self._run_job("Consolidate Media", _work, _done)


    def on_edit_paths(self) -> None:
        dialog = SourcesPathsDialog(service=self.service, parent=self)
        if dialog.exec_() != QDialog.Accepted:
            return
        res = dialog.build_result()
        saved = self.service.save_paths(
            res["paths"],
            media_specs=res["media_specs"],
            consolidate_dest=res["consolidate_dest"],
        )
        self.log(f"Saved local path overrides to {saved.as_posix()} and media sources to {local_sources_yaml_path(self.paths.media_sources_yaml).as_posix()}")
        self.reload_catalogs()


    def closeEvent(self, event) -> None:
        self._poll_timer.stop()
        if self._cancel_event is not None:
            self._cancel_event.set()
        if self._active_thread is not None and self._active_thread.isRunning():
            self._active_thread.quit()
            self._active_thread.wait(2000)
        if self._catalog_refresh_thread is not None and self._catalog_refresh_thread.isRunning():
            self._catalog_refresh_thread.quit()
            self._catalog_refresh_thread.wait(1500)
        super().closeEvent(event)


def launch_offline_data_manager(paths: Optional[AppPaths] = None, config_yaml: Optional[Union[str, Path]] = None, discover_on_start: bool = False, block: bool = True) -> PhoOfflineDataManagerWindow:
    """Launch the Pho Offline Data Manager desktop application."""
    # Pin Qt binding before any later pyqtgraph / Batch Lab import can pull PyQt6.
    import phoofflineeeganalysis.batch_lab._qt_env  # noqa: F401

    from phopybehavioralhelper.bootstrap import ensure_loaded

    ensure_loaded()

    app = QApplication.instance()
    created_app = False
    if app is None:
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PhoOfflineEEGAnalysis.OfflineDataManager")
        app = QApplication(sys.argv)
        created_app = True
    DesignTokens.apply_dark_palette(app)

    icon = load_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)

    resolved_paths = paths if paths is not None else AppPaths.load(config_yaml=config_yaml)
    service = OfflineDataManagerService(paths=resolved_paths)
    window = PhoOfflineDataManagerWindow(service=service)
    window.show()
    if discover_on_start:
        window.on_discover_sessions()
    if created_app and block:
        app.exec_()
    return window


def create_preview_main_window() -> PhoOfflineDataManagerWindow:
    from phoofflineeeganalysis.offline_data_manager.ui.sample_data import SAMPLE_ANCHOR_DAY, build_populated_sample_service

    tmp_root = Path(tempfile.mkdtemp(prefix="pho_odm_main_preview_"))
    svc = build_populated_sample_service(tmp_root)
    win = PhoOfflineDataManagerWindow(service=svc, auto_select_latest_day=False)
    win.calendar_panel.set_selected_day(SAMPLE_ANCHOR_DAY)
    win._on_day_selected(SAMPLE_ANCHOR_DAY)
    if win.day_detail_panel.records_list.count() > 0:
        win.day_detail_panel.records_list.setCurrentRow(0)
    win.log("Preview ready — Pho Offline Data Manager initialized with sample multimodal catalog.")
    return win


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Preview or capture PhoOfflineDataManagerWindow.")
    parser.add_argument("--grab", type=Path, default=None, help="Optional output PNG path for offscreen screenshot capture")
    args = parser.parse_args()

    app = QApplication.instance() or QApplication(sys.argv)
    icon = load_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    win = create_preview_main_window()
    win.resize(1440, 900)
    win.show()
    app.processEvents()
    if args.grab is not None:
        args.grab.parent.mkdir(parents=True, exist_ok=True)
        win.grab().save(str(args.grab))
        win.close()
        app.processEvents()
        raise SystemExit(0)
    raise SystemExit(app.exec_())
