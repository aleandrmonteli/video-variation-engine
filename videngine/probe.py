"""FFprobe wrapper returning structured media information."""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path

from . import tools
from .errors import ProbeError

HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}


def _rate(s: str | None) -> float | None:
    if not s or s in ("0/0", "0"):
        return None
    try:
        return float(Fraction(s))
    except (ValueError, ZeroDivisionError):
        return None


def _f(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@dataclass
class VideoStream:
    index: int
    codec: str
    width: int
    height: int
    frame_rate: float | None
    pix_fmt: str | None
    bit_depth: int | None
    duration: float | None
    start_time: float | None
    nb_frames: int | None
    color_primaries: str | None
    color_transfer: str | None
    color_space: str | None
    color_range: str | None
    field_order: str | None
    rotation: float | None
    sample_aspect_ratio: str | None

    @property
    def is_hdr(self) -> bool:
        return (self.color_transfer or "") in HDR_TRANSFERS


@dataclass
class AudioStream:
    index: int
    codec: str
    sample_rate: int | None
    channels: int | None
    channel_layout: str | None
    duration: float | None
    start_time: float | None
    bit_rate: int | None


@dataclass
class MediaInfo:
    path: str
    format_name: str
    duration: float | None
    size_bytes: int
    bit_rate: int | None
    tags: dict = field(default_factory=dict)
    chapters: list = field(default_factory=list)
    video: list[VideoStream] = field(default_factory=list)
    audio: list[AudioStream] = field(default_factory=list)

    @property
    def primary_video(self) -> VideoStream | None:
        return self.video[0] if self.video else None

    @property
    def primary_audio(self) -> AudioStream | None:
        return self.audio[0] if self.audio else None

    def to_dict(self) -> dict:
        d = asdict(self)
        if self.primary_video:
            d["is_hdr"] = self.primary_video.is_hdr
        return d


def _bit_depth(stream: dict) -> int | None:
    raw = stream.get("bits_per_raw_sample")
    if raw and str(raw).isdigit():
        return int(raw)
    pf = stream.get("pix_fmt") or ""
    for depth in (16, 14, 12, 10):
        if f"p{depth}" in pf:
            return depth
    return 8 if pf else None


def probe(path: str | Path) -> MediaInfo:
    path = Path(path)
    if not path.is_file():
        raise ProbeError(f"File not found: {path}")
    cmd = [tools.ffprobe_bin(), "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams", "-show_chapters", str(path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise ProbeError(f"ffprobe failed for {path}: {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format", {})
    if not data.get("streams"):
        raise ProbeError(f"No media streams found in {path}")
    info = MediaInfo(
        path=str(path),
        format_name=fmt.get("format_name", ""),
        duration=_f(fmt.get("duration")),
        size_bytes=int(fmt.get("size") or path.stat().st_size),
        bit_rate=int(fmt["bit_rate"]) if str(fmt.get("bit_rate", "")).isdigit() else None,
        tags={k.lower(): v for k, v in (fmt.get("tags") or {}).items()},
        chapters=[{"start": _f(c.get("start_time")), "end": _f(c.get("end_time")),
                   "title": (c.get("tags") or {}).get("title")} for c in data.get("chapters", [])],
    )
    for s in data["streams"]:
        kind = s.get("codec_type")
        if kind == "video" and not (s.get("disposition") or {}).get("attached_pic"):
            rotation = None
            for sd in s.get("side_data_list", []) or []:
                if "rotation" in sd:
                    rotation = _f(sd["rotation"])
            nbf = s.get("nb_frames")
            info.video.append(VideoStream(
                index=s["index"], codec=s.get("codec_name", ""),
                width=int(s.get("width") or 0), height=int(s.get("height") or 0),
                frame_rate=_rate(s.get("avg_frame_rate")) or _rate(s.get("r_frame_rate")),
                pix_fmt=s.get("pix_fmt"), bit_depth=_bit_depth(s),
                duration=_f(s.get("duration")), start_time=_f(s.get("start_time")),
                nb_frames=int(nbf) if str(nbf or "").isdigit() else None,
                color_primaries=s.get("color_primaries"), color_transfer=s.get("color_transfer"),
                color_space=s.get("color_space"), color_range=s.get("color_range"),
                field_order=s.get("field_order"), rotation=rotation,
                sample_aspect_ratio=s.get("sample_aspect_ratio"),
            ))
        elif kind == "audio":
            info.audio.append(AudioStream(
                index=s["index"], codec=s.get("codec_name", ""),
                sample_rate=int(s["sample_rate"]) if s.get("sample_rate") else None,
                channels=s.get("channels"), channel_layout=s.get("channel_layout"),
                duration=_f(s.get("duration")), start_time=_f(s.get("start_time")),
                bit_rate=int(s["bit_rate"]) if str(s.get("bit_rate", "")).isdigit() else None,
            ))
    if not info.video:
        raise ProbeError(f"No video stream found in {path}")
    return info


def stream_durations(path: str | Path) -> tuple[float | None, float | None]:
    """Return (video_duration, audio_duration) from the last decoded packet timestamps.

    Container-reported stream durations are not always present (e.g. MKV/WebM),
    so we read packet timestamps which works for all supported containers.
    """
    out = []
    for sel in ("v:0", "a:0"):
        cmd = [tools.ffprobe_bin(), "-v", "error", "-select_streams", sel,
               "-show_entries", "packet=pts_time,duration_time", "-of", "csv=p=0", str(path)]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        end = None
        for line in proc.stdout.splitlines():
            parts = line.strip().strip(",").split(",")
            try:
                pts = float(parts[0])
                dur = float(parts[1]) if len(parts) > 1 and parts[1] not in ("", "N/A") else 0.0
            except (ValueError, IndexError):
                continue
            end = max(end or 0.0, pts + dur)
        out.append(end)
    return out[0], out[1]
