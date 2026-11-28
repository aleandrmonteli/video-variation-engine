"""Quality assessment: SHA-256 integrity, SSIM / PSNR / VMAF and alignment checks.

A different SHA-256 only means the files differ byte-for-byte. It is *not*
evidence that the content is perceptually unique, and it says nothing about
how any platform will classify the video.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

import numpy as np

from . import tools
from .probe import MediaInfo, probe

HASH_NOTE = ("SHA-256 verifies binary identity/integrity only. Different hashes do not "
             "establish perceptually unique content.")


def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def check_alignment(ref: MediaInfo, dist: MediaInfo, duration_tol: float = 0.1) -> tuple[bool, str]:
    """Return (aligned, reason). Inputs are aligned when frames correspond 1:1 in time."""
    rv, dv = ref.primary_video, dist.primary_video
    if rv.frame_rate and dv.frame_rate and abs(rv.frame_rate - dv.frame_rate) > 0.01:
        return False, f"frame rates differ ({rv.frame_rate:.3f} vs {dv.frame_rate:.3f})"
    rd, dd = ref.duration or 0, dist.duration or 0
    if abs(rd - dd) > duration_tol:
        return False, f"durations differ ({rd:.3f}s vs {dd:.3f}s)"
    rar, dar = rv.width / rv.height, dv.width / dv.height
    if abs(rar - dar) > 0.01:
        return False, f"aspect ratios differ ({rv.width}x{rv.height} vs {dv.width}x{dv.height})"
    return True, "aligned"


def _lavfi_compare(ref: str, dist: str, rw: int, rh: int, metric: str, extra: str = "",
                   threads: int | None = None) -> str:
    # Distorted input first, reference second (FFmpeg convention for ssim/psnr/libvmaf).
    graph = (f"[0:v]scale={rw}:{rh}:flags=bicubic,format=yuv420p,setpts=PTS-STARTPTS[d];"
             f"[1:v]format=yuv420p,setpts=PTS-STARTPTS[r];[d][r]{metric}{extra}")
    cmd = [tools.ffmpeg_bin(), "-hide_banner", "-nostdin", "-i", str(dist), "-i", str(ref),
           "-lavfi", graph, "-f", "null", "-"]
    if threads:
        cmd[1:1] = ["-threads", str(threads)]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip().splitlines()[-1] if proc.stderr else "ffmpeg failed")
    return proc.stderr


def ssim(ref: str | Path, dist: str | Path, ref_info: MediaInfo | None = None) -> float:
    ri = ref_info or probe(ref)
    out = _lavfi_compare(str(ref), str(dist), ri.primary_video.width, ri.primary_video.height, "ssim")
    m = re.findall(r"SSIM .*All:([\d.]+)", out)
    if not m:
        raise RuntimeError("Could not parse SSIM output")
    return float(m[-1])


def psnr(ref: str | Path, dist: str | Path, ref_info: MediaInfo | None = None) -> float:
    ri = ref_info or probe(ref)
    out = _lavfi_compare(str(ref), str(dist), ri.primary_video.width, ri.primary_video.height, "psnr")
    m = re.findall(r"PSNR .*average:([\d.]+|inf)", out)
    if not m:
        raise RuntimeError("Could not parse PSNR output")
    return float("inf") if m[-1] == "inf" else float(m[-1])


def vmaf_available() -> bool:
    return tools.has_filter("libvmaf")


def vmaf(ref: str | Path, dist: str | Path, ref_info: MediaInfo | None = None) -> float:
    if not vmaf_available():
        raise RuntimeError("VMAF unavailable: this FFmpeg build was compiled without libvmaf")
    ri = ref_info or probe(ref)
    out = _lavfi_compare(str(ref), str(dist), ri.primary_video.width, ri.primary_video.height, "libvmaf")
    m = re.findall(r"VMAF score[:=]\s*([\d.]+)", out)
    if not m:
        raise RuntimeError("Could not parse VMAF output")
    return float(m[-1])


def _summarize(values: list[float]) -> dict:
    arr = np.array(values, dtype=np.float64)
    finite = arr[np.isfinite(arr)]
    if not len(arr):
        raise RuntimeError("no per-frame values were produced")
    def r(x): return round(float(x), 6)
    if len(finite) == 0:  # every frame identical (PSNR = inf)
        return {"mean": float("inf"), "min": float("inf"), "p05": float("inf"),
                "max": float("inf"), "frames": len(arr)}
    return {"mean": r(finite.mean()) if len(finite) == len(arr) else float("inf"),
            "min": r(finite.min()), "p05": r(np.percentile(finite, 5)), "max": r(arr.max()),
            "frames": len(arr)}


def frame_stats(ref: str | Path, dist: str | Path, metric: str,
                ref_info: MediaInfo | None = None, threads: int | None = None) -> dict:
    """Per-frame SSIM or PSNR, summarised as mean / min / 5th percentile / max.

    The mean is the arithmetic mean of per-frame values (for PSNR this differs
    slightly from FFmpeg's MSE-pooled "average" figure).
    """
    import tempfile
    from .filters import escape_filter_value
    if metric not in ("ssim", "psnr"):
        raise ValueError("frame_stats supports 'ssim' and 'psnr'")
    ri = ref_info or probe(ref)
    with tempfile.TemporaryDirectory(prefix="videngine-stats-") as td:
        log = Path(td) / f"{metric}.log"
        _lavfi_compare(str(ref), str(dist), ri.primary_video.width, ri.primary_video.height,
                       metric, f"=stats_file={escape_filter_value(str(log))}", threads)
        key = "All:" if metric == "ssim" else "psnr_avg:"
        values = []
        for line in log.read_text().splitlines():
            for tok in line.split():
                if tok.startswith(key):
                    v = tok[len(key):]
                    values.append(float("inf") if v == "inf" else float(v))
    return _summarize(values)


def measure(ref: str | Path, dist: str | Path, metrics=("ssim", "psnr", "vmaf"),
            threads: int | None = None) -> dict:
    """Like :func:`compare` but with per-frame statistics for SSIM and PSNR."""
    ri, di = probe(ref), probe(dist)
    aligned, reason = check_alignment(ri, di)
    result: dict = {"aligned": aligned, "alignment_reason": reason, "metrics": {}}
    if not aligned:
        result["note"] = "Metrics skipped: inputs are not aligned."
        return result
    for name in metrics:
        try:
            if name in ("ssim", "psnr"):
                result["metrics"][name] = frame_stats(ref, dist, name, ri, threads)
            elif name == "vmaf":
                result["metrics"][name] = {"mean": vmaf(ref, dist, ri)}
            else:
                raise ValueError(f"unknown metric {name!r}")
        except Exception as e:  # reported, never hidden
            result["metrics"][name] = {"mean": None, "error": str(e)}
    return result


def compare(ref: str | Path, dist: str | Path, metrics=("ssim", "psnr", "vmaf")) -> dict:
    """Compute quality metrics if the two files are temporally/spatially aligned."""
    ri, di = probe(ref), probe(dist)
    aligned, reason = check_alignment(ri, di)
    result: dict = {"reference": str(ref), "distorted": str(dist), "aligned": aligned,
                    "alignment_reason": reason, "metrics": {}}
    if not aligned:
        result["note"] = "Metrics skipped: inputs are not aligned, so SSIM/PSNR/VMAF would be meaningless."
        return result
    if (ri.primary_video.width, ri.primary_video.height) != (di.primary_video.width, di.primary_video.height):
        result["note"] = "Distorted video was scaled to the reference resolution before comparison."
    funcs = {"ssim": ssim, "psnr": psnr, "vmaf": vmaf}
    for name in metrics:
        try:
            result["metrics"][name] = {"value": funcs[name](ref, dist, ri)}
        except Exception as e:  # report rather than hide
            result["metrics"][name] = {"value": None, "error": str(e)}
    return result


# ----------------------------------------------------------------------------- #
# Frame-level helpers (NumPy / OpenCV) used for previews
# ----------------------------------------------------------------------------- #

def frame_psnr(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        raise ValueError("frames must have identical shapes")
    mse = np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2)
    return float("inf") if mse == 0 else float(10 * np.log10(255.0 ** 2 / mse))


def frame_ssim(a: np.ndarray, b: np.ndarray) -> float:
    """Single-scale SSIM on luma using OpenCV Gaussian windows (Wang et al. 2004)."""
    import cv2
    if a.shape != b.shape:
        raise ValueError("frames must have identical shapes")
    if a.ndim == 3:
        a = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
        b = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    x, y = a.astype(np.float64), b.astype(np.float64)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    blur = lambda m: cv2.GaussianBlur(m, (11, 11), 1.5)  # noqa: E731
    mx, my = blur(x), blur(y)
    sxx, syy, sxy = blur(x * x) - mx * mx, blur(y * y) - my * my, blur(x * y) - mx * my
    s = ((2 * mx * my + c1) * (2 * sxy + c2)) / ((mx * mx + my * my + c1) * (sxx + syy + c2))
    return float(s.mean())
