"""mEYE ONNX pupillometry: pupil area/center plus eye and blink probabilities."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

import numpy as np

from phoofflineeeganalysis.eye_video.extractors.base import FrameFeatureExtractor, register_extractor
from phoofflineeeganalysis.eye_video.meye_backend import predict_crop, resolve_meye_model_path
from phoofflineeeganalysis.eye_video.postprocess import process_pupil_series
from phoofflineeeganalysis.eye_video.roi import crop_square_roi, square_roi_box


@register_extractor
class MeyeOnnxExtractor(FrameFeatureExtractor):
    id = "meye_onnx"
    version = "1"
    default_params: Dict[str, Any] = {"thr": 0.5, "blink_thresh": 0.5, "median_window": 7, "black_mean": 8.0}
    description = "mEYE ONNX pupil segmentation (area, center, eye/blink probabilities)."

    @classmethod
    def is_available(cls) -> bool:
        try:
            resolve_meye_model_path()
            import onnxruntime  # noqa: F401
            return True
        except Exception:
            return False


    def process_batch(self, batch, params: Mapping[str, Any]) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        black_mean = float(params.get("black_mean", 8.0))
        thr = float(params.get("thr", 0.5))
        for frame in batch.frames:
            if frame is None or float(np.mean(frame)) < black_mean:
                rows.append(_empty_row())
                continue
            box = square_roi_box(frame)
            crop, box = crop_square_roi(frame, box)
            pred = predict_crop(crop, thr=thr)
            x0, y0, _, _ = box
            rows.append({
                "pupil_area": pred["pupil_area"],
                "pupil_x": (pred["pupil_x"] + x0) if np.isfinite(pred["pupil_x"]) else float("nan"),
                "pupil_y": (pred["pupil_y"] + y0) if np.isfinite(pred["pupil_y"]) else float("nan"),
                "eye_prob": pred["eye_prob"],
                "blink_prob": pred["blink_prob"],
                "roi_x0": float(box[0]),
                "roi_y0": float(box[1]),
                "roi_x1": float(box[2]),
                "roi_y1": float(box[3]),
            })
        ## END for frame in batch.frames...

        return rows


def apply_meye_postprocess(df, params: Mapping[str, Any]):
    """Add ``processed_pupil`` after a full-video mEYE (or CSV) table is assembled."""
    if df is None or df.empty or "pupil_area" not in df.columns:
        return df
    out = df.copy()
    pupil = out["pupil_area"].to_numpy(dtype=float)
    pupil = np.where(np.isfinite(pupil) & (pupil > 0), pupil, np.nan)
    blink = out["blink_prob"].to_numpy(dtype=float) if "blink_prob" in out.columns else None
    out["processed_pupil"] = process_pupil_series(pupil, blink, blink_thresh=float(params.get("blink_thresh", 0.5)), median_window=int(params.get("median_window", 7)))
    return out


def _empty_row() -> Dict[str, Any]:
    return {"pupil_area": float("nan"), "pupil_x": float("nan"), "pupil_y": float("nan"), "eye_prob": 0.0, "blink_prob": 0.0, "roi_x0": float("nan"), "roi_y0": float("nan"), "roi_x1": float("nan"), "roi_y1": float("nan")}
