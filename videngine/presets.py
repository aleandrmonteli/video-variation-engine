"""Named export / editing presets.

Built-in presets only choose delivery formats; they apply no creative edits.
User presets are JSON files with optional "description", "edit" and "export" keys.
"""

from __future__ import annotations

from pathlib import Path

from .config import ConfigError, JobConfig, deep_merge, load_job, load_json

BUILTIN: dict[str, dict] = {
    "web-h264": {
        "description": "General-purpose MP4 / H.264 CRF 20, AAC 192k (default)",
        "export": {"container": "mp4", "video_codec": "h264", "crf": 20, "preset": "medium",
                   "audio_codec": "aac", "audio_bitrate_kbps": 192},
    },
    "web-h264-720p": {
        "description": "MP4 / H.264 CRF 21 scaled to fit 1280x720, AAC 160k",
        "export": {"container": "mp4", "video_codec": "h264", "crf": 21, "resolution": "720p",
                   "audio_codec": "aac", "audio_bitrate_kbps": 160},
    },
    "archive-h265-10bit": {
        "description": "MKV / H.265 10-bit CRF 18 slow, Opus 192k (HDR-capable)",
        "export": {"container": "mkv", "video_codec": "h265", "crf": 18, "preset": "slow",
                   "bit_depth": 10, "audio_codec": "opus", "audio_bitrate_kbps": 192},
    },
    "webm-vp9": {
        "description": "WebM / VP9 CRF 32, Opus 128k",
        "export": {"container": "webm", "video_codec": "vp9", "crf": 32,
                   "audio_codec": "opus", "audio_bitrate_kbps": 128},
    },
    "av1-mkv": {
        "description": "MKV / AV1 (SVT-AV1) CRF 30, Opus 160k",
        "export": {"container": "mkv", "video_codec": "av1", "crf": 30,
                   "audio_codec": "opus", "audio_bitrate_kbps": 160},
    },
    "edit-master-mov": {
        "description": "MOV / H.264 CRF 16, PCM audio for editing round-trips",
        "export": {"container": "mov", "video_codec": "h264", "crf": 16, "preset": "slow",
                   "audio_codec": "pcm"},
    },
    "streaming-cbr-1080p": {
        "description": "MP4 / H.264 CBR 6 Mb/s at 1080p, AAC 160k",
        "export": {"container": "mp4", "video_codec": "h264", "rate_control": "cbr",
                   "bitrate_kbps": 6000, "resolution": "1080p", "audio_codec": "aac",
                   "audio_bitrate_kbps": 160},
    },
}


def available(preset_dirs: list[Path] = ()) -> dict[str, dict]:
    out = dict(BUILTIN)
    for d in preset_dirs:
        d = Path(d)
        if d.is_dir():
            for f in sorted(d.glob("*.json")):
                out[f.stem] = load_json(f)
    return out


def resolve(name: str, preset_dirs: list[Path] = ()) -> dict:
    presets = available(preset_dirs)
    if name not in presets:
        raise ConfigError(f"Unknown preset {name!r}; available: {sorted(presets)}")
    data = dict(presets[name])
    data.pop("description", None)
    return data


def build_job(name: str, preset: str | None = None, overrides: dict | None = None,
              preset_dirs: list[Path] = ()) -> JobConfig:
    base: dict = resolve(preset, preset_dirs) if preset else {}
    data = deep_merge(base, overrides or {})
    data["name"] = name
    return load_job(data)
