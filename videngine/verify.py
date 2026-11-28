"""Post-export validation: playback/decoding, dimensions, duration, frame rate and A/V sync."""

from __future__ import annotations

import subprocess
from pathlib import Path

from . import tools
from .filters import FilterPlan
from .probe import MediaInfo, probe, stream_durations

AV_SYNC_TOLERANCE = 0.10      # seconds between audio and video stream ends
# ITU-R BT.1359 detectability threshold for audio/video offset (~45 ms).
START_TOLERANCE = 0.045


def decode_check(path: str | Path, threads: int | None = None) -> list[str]:
    """Fully decode every stream; return any decoder error lines (empty = clean)."""
    cmd = [tools.ffmpeg_bin(), "-hide_banner", "-nostdin", "-v", "error", "-xerror"]
    if threads:
        cmd += ["-threads", str(threads)]
    cmd += ["-i", str(path), "-map", "0", "-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    errors = [l for l in proc.stderr.splitlines() if l.strip()]
    if proc.returncode != 0 and not errors:
        errors = [f"ffmpeg exited with code {proc.returncode}"]
    return errors


def _check(name: str, passed: bool, expected, actual, detail: str = "") -> dict:
    d = {"name": name, "passed": bool(passed), "expected": expected, "actual": actual}
    if detail:
        d["detail"] = detail
    return d


def verify_output(path: str | Path, plan: FilterPlan, threads: int | None = None) -> dict:
    checks = []
    try:
        info: MediaInfo = probe(path)
    except Exception as e:
        return {"passed": False, "checks": [_check("probe", False, "readable", str(e))]}
    v = info.primary_video
    errors = decode_check(path, threads)
    checks.append(_check("decode", not errors, "no decoding errors", errors[:10] or "clean"))
    checks.append(_check("dimensions", (v.width, v.height) == (plan.width, plan.height),
                         f"{plan.width}x{plan.height}", f"{v.width}x{v.height}"))
    vdur, adur = stream_durations(path)
    if plan.duration is not None:
        fps = plan.frame_rate or v.frame_rate or 25
        tol = max(0.15, 2.0 / fps)
        actual = vdur if vdur is not None else info.duration
        checks.append(_check("duration", actual is not None and abs(actual - plan.duration) <= tol,
                             round(plan.duration, 3), round(actual, 3) if actual else None,
                             f"tolerance ±{tol:.3f}s"))
    if plan.frame_rate and v.frame_rate:
        checks.append(_check("frame_rate", abs(v.frame_rate - plan.frame_rate) <= 0.01,
                             round(plan.frame_rate, 3), round(v.frame_rate, 3)))
    checks.append(_check("audio_present", bool(info.audio) == plan.has_audio,
                         plan.has_audio, bool(info.audio)))
    if info.audio and info.video and vdur is not None and adur is not None:
        a = info.primary_audio
        # Negative start times are encoder priming (e.g. AAC/Opus pre-roll) that
        # decoders discard, so the effective presentation start is clamped at 0.
        start_diff = abs(max(a.start_time or 0, 0) - max(v.start_time or 0, 0))
        end_diff = abs(adur - vdur)
        checks.append(_check("av_sync_start", start_diff <= START_TOLERANCE, f"<= {START_TOLERANCE}s",
                             round(start_diff, 4)))
        checks.append(_check("av_sync_end", end_diff <= AV_SYNC_TOLERANCE, f"<= {AV_SYNC_TOLERANCE}s",
                             round(end_diff, 4), f"video {vdur:.3f}s, audio {adur:.3f}s"))
    return {"passed": all(c["passed"] for c in checks), "checks": checks,
            "output_info": info.to_dict()}
