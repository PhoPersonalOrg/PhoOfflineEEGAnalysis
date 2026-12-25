"""Decimated frame reading for behavior analyses, with frames anchored to absolute UTC time."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import numpy as np


@dataclass
class VideoInfo:
    """Static properties of an opened video. Coordinates downstream are normalized by ``max(width, height)``."""

    video_path: Path
    fps: float
    n_frames: int
    width: int
    height: int
    duration_s: float
    start_unix: float
    time_scale: float = 1.0
    sample_fps: float = 4.0
    resized_width: int = 0
    resized_height: int = 0

    @property
    def norm_scale(self) -> float:
        return float(max(self.resized_width or self.width, self.resized_height or self.height, 1))


@dataclass
class FrameBatch:
    """A batch of sampled frames. ``shared`` carries per-frame results between extractors within one batch."""

    frame_idx: np.ndarray
    t_rel_s: np.ndarray
    t_unix: np.ndarray
    frames: List[np.ndarray]
    info: VideoInfo
    shared: Dict[str, Any] = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.frames)


class FrameSource:
    """Iterate sampled frames of a video at ``sample_fps`` (decoding every frame, retrieving only sampled ones).

    Usage:
        src = FrameSource(video_path, start_unix=1765000000.0, sample_fps=4.0)
        info = src.open()
        for batch in src.iter_batches(batch_size=32):
            ...
    """

    def __init__(self, video_path: Path, start_unix: float, sample_fps: float = 4.0, resize_max: Optional[int] = 640, duration_hint_s: Optional[float] = None, fps_hint: Optional[float] = None, max_duration_s: Optional[float] = None):
        self.max_duration_s = float(max_duration_s) if max_duration_s else None
        self.video_path = Path(video_path)
        self.start_unix = float(start_unix)
        self.sample_fps = float(sample_fps)
        self.resize_max = int(resize_max) if resize_max else None
        self.duration_hint_s = float(duration_hint_s) if duration_hint_s else None
        self.fps_hint = float(fps_hint) if fps_hint else None
        self.info: Optional[VideoInfo] = None


    def _resized_size(self, width: int, height: int) -> Tuple[int, int]:
        if not self.resize_max or max(width, height) <= self.resize_max:
            return int(width), int(height)
        scale = self.resize_max / float(max(width, height))
        return int(round(width * scale)), int(round(height * scale))


    def open(self) -> VideoInfo:
        import cv2

        cap = cv2.VideoCapture(str(self.video_path))
        if not cap.isOpened():
            raise IOError(f"Could not open video: {self.video_path}")
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0) or (self.fps_hint or 30.0)
        n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        cap.release()
        container_duration = (n_frames / fps) if (n_frames > 0 and fps > 0) else 0.0
        time_scale = 1.0
        if self.duration_hint_s and container_duration > 0:
            ratio = self.duration_hint_s / container_duration
            if 0.8 <= ratio <= 1.25:
                time_scale = ratio
        duration_s = container_duration * time_scale if container_duration > 0 else (self.duration_hint_s or 0.0)
        rw, rh = self._resized_size(width, height)
        self.info = VideoInfo(video_path=self.video_path, fps=fps, n_frames=n_frames, width=width, height=height, duration_s=duration_s, start_unix=self.start_unix, time_scale=time_scale, sample_fps=self.sample_fps, resized_width=rw, resized_height=rh)
        return self.info


    def _iter_raw_cv2(self) -> Iterator[Tuple[int, np.ndarray]]:
        import cv2

        info = self.info
        cap = cv2.VideoCapture(str(self.video_path))
        if not cap.isOpened():
            raise IOError(f"Could not open video: {self.video_path}")
        step = max(1.0, info.fps / max(self.sample_fps, 1e-6))
        next_sample = 0.0
        idx = 0
        max_idx = int(self.max_duration_s * info.fps) if self.max_duration_s else None
        try:
            while True:
                if max_idx is not None and idx >= max_idx:
                    break
                ok = cap.grab()
                if not ok:
                    break
                if idx + 1e-9 >= next_sample:
                    ok, frame = cap.retrieve()
                    if ok and frame is not None:
                        yield idx, frame
                    next_sample += step
                idx += 1
        finally:
            cap.release()


    def _iter_raw_deffcode(self) -> Iterator[Tuple[int, np.ndarray]]:
        from deffcode import FFdecoder

        info = self.info
        step = max(1.0, info.fps / max(self.sample_fps, 1e-6))
        next_sample = 0.0
        decoder = FFdecoder(str(self.video_path), frame_format="bgr24").formulate()
        try:
            max_idx = int(self.max_duration_s * info.fps) if self.max_duration_s else None
            for idx, frame in enumerate(decoder.generateFrame()):
                if frame is None or (max_idx is not None and idx >= max_idx):
                    break
                if idx + 1e-9 >= next_sample:
                    yield idx, frame
                    next_sample += step
            ## END for idx, frame in enumerate(decoder.generateFrame())...

        finally:
            decoder.terminate()


    def iter_frames(self) -> Iterator[Tuple[int, float, float, np.ndarray]]:
        """Yield ``(frame_idx, t_rel_s, t_unix, bgr_frame)`` for each sampled frame."""
        import cv2

        info = self.info or self.open()
        rw, rh = info.resized_width, info.resized_height
        needs_resize = (rw, rh) != (info.width, info.height) and rw > 0 and rh > 0
        yielded_any = False
        try:
            raw_iter = self._iter_raw_cv2()
            for idx, frame in raw_iter:
                yielded_any = True
                if needs_resize:
                    frame = cv2.resize(frame, (rw, rh), interpolation=cv2.INTER_AREA)
                t_rel = (idx / info.fps) * info.time_scale
                yield idx, t_rel, info.start_unix + t_rel, frame
            ## END for idx, frame in raw_iter...

        except IOError:
            if yielded_any:
                raise
        if yielded_any:
            return
        try:
            raw_iter = self._iter_raw_deffcode()
        except ImportError:
            return
        for idx, frame in raw_iter:
            if needs_resize:
                frame = cv2.resize(frame, (rw, rh), interpolation=cv2.INTER_AREA)
            t_rel = (idx / info.fps) * info.time_scale
            yield idx, t_rel, info.start_unix + t_rel, frame
        ## END for idx, frame in raw_iter...


    def iter_batches(self, batch_size: int = 32) -> Iterator[FrameBatch]:
        info = self.info or self.open()
        idxs: List[int] = []
        t_rels: List[float] = []
        t_unixes: List[float] = []
        frames: List[np.ndarray] = []
        for idx, t_rel, t_unix, frame in self.iter_frames():
            idxs.append(idx)
            t_rels.append(t_rel)
            t_unixes.append(t_unix)
            frames.append(frame)
            if len(frames) >= batch_size:
                yield FrameBatch(frame_idx=np.asarray(idxs, dtype=np.int64), t_rel_s=np.asarray(t_rels), t_unix=np.asarray(t_unixes), frames=frames, info=info)
                idxs, t_rels, t_unixes, frames = [], [], [], []
        ## END for idx, t_rel, t_unix, frame in self.iter_frames()...

        if frames:
            yield FrameBatch(frame_idx=np.asarray(idxs, dtype=np.int64), t_rel_s=np.asarray(t_rels), t_unix=np.asarray(t_unixes), frames=frames, info=info)


    def expected_num_samples(self) -> int:
        info = self.info or self.open()
        if info.n_frames <= 0:
            return 0
        step = max(1.0, info.fps / max(self.sample_fps, 1e-6))
        return int(np.ceil(info.n_frames / step))


__all__ = ["VideoInfo", "FrameBatch", "FrameSource"]
