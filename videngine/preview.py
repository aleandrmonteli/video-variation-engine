"""Before/after still-frame previews rendered with FFmpeg and composed with OpenCV.

Previews apply spatial, colour and texture edits. Temporal edits (speed, frame
rate, trims, fades) and audio edits cannot be shown in a still frame and are
listed in the returned ``omitted`` field instead.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np

from . import quality, tools
from .config import EditSettings, ExportSettings
from .errors import ProcessingError
from .filters import build_plan
from .probe import MediaInfo, probe


def _grab(source: Path, t: float, vf: str) -> np.ndarray:
    cmd = [tools.ffmpeg_bin(), "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{t:.3f}",
           "-i", str(source), "-frames:v", "1", "-vf", vf + ",format=bgr24",
           "-f", "image2pipe", "-vcodec", "png", "-"]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0 or not proc.stdout:
        raise ProcessingError(f"Preview extraction failed: {proc.stderr.decode(errors='replace')[-500:]}")
    img = cv2.imdecode(np.frombuffer(proc.stdout, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ProcessingError("Could not decode preview frame")
    return img


def _label(img: np.ndarray, text: str) -> np.ndarray:
    out = img.copy()
    scale = max(0.5, img.shape[1] / 800)
    th = max(1, int(scale * 2))
    (tw, tht), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, th)
    cv2.rectangle(out, (0, 0), (tw + 16, tht + 16), (0, 0, 0), -1)
    cv2.putText(out, text, (8, tht + 8), cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), th, cv2.LINE_AA)
    return out


def omitted_edits(edit: EditSettings) -> list[str]:
    t, a = edit.temporal, edit.audio
    om = []
    if t.speed != 1: om.append("speed")
    if t.frame_rate: om.append("frame_rate")
    if t.trim_start or t.trim_end: om.append("trim")
    if t.fade_in or t.fade_out: om.append("video fades")
    if t.interpolation or t.blending: om.append("interpolation/blending")
    if edit.texture.grain: om.append("grain (temporal noise varies per frame)")
    if (a.gain_db or a.pitch_semitones or a.eq or a.balance or a.fade_in or a.fade_out
            or a.normalize or a.compress):
        om.append("audio edits")
    return om


def render_preview(source: str | Path, edit: EditSettings, export: ExportSettings,
                   timestamp: float | None = None, out_path: str | Path | None = None,
                   max_width: int = 960, info: MediaInfo | None = None) -> dict:
    source = Path(source)
    info = info or probe(source)
    dur = info.duration or 0
    t = min(max(0.0, timestamp if timestamp is not None else dur / 2), max(0.0, dur - 0.05))
    plan = build_plan(info, edit, export, for_preview=True)
    before = _grab(source, t, "format=yuv420p")
    after = _grab(source, t, plan.vf)
    # scale both panels to a common height for side-by-side display
    h = min(before.shape[0], after.shape[0], 720)
    def fit(img):
        return cv2.resize(img, (max(2, int(img.shape[1] * h / img.shape[0])), h),
                          interpolation=cv2.INTER_AREA)
    b, a = fit(before), fit(after)
    sep = np.full((h, 4, 3), 128, np.uint8)
    combo = np.hstack([_label(b, "Before"), sep, _label(a, "After")])
    if combo.shape[1] > max_width * 2:
        f = max_width * 2 / combo.shape[1]
        combo = cv2.resize(combo, (int(combo.shape[1] * f), int(combo.shape[0] * f)),
                           interpolation=cv2.INTER_AREA)
    result = {"timestamp": t, "before": before, "after": after, "side_by_side": combo,
              "omitted": omitted_edits(edit)}
    if before.shape == after.shape:
        result["frame_psnr"] = quality.frame_psnr(before, after)
        result["frame_ssim"] = quality.frame_ssim(before, after)
    if out_path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(out_path), combo):
            raise ProcessingError(f"Could not write preview image to {out_path}")
        result["path"] = str(out_path)
    return result
