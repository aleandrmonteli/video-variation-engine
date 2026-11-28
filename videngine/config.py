"""Configuration model with neutral defaults and strict validation.

Every optional filter is disabled / neutral by default, so an empty
configuration produces a plain re-encode of the source. Unknown keys are
rejected rather than silently ignored.
"""

from __future__ import annotations

import dataclasses
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, get_args, get_origin, get_type_hints

from .errors import ConfigError, UnsupportedFeatureError


# --------------------------------------------------------------------------- #
# Generic strict dict -> dataclass conversion
# --------------------------------------------------------------------------- #

def _convert(tp: Any, value: Any, path: str) -> Any:
    origin = get_origin(tp)
    if origin is Optional or (origin is not None and type(None) in get_args(tp)):
        if value is None:
            return None
        inner = [a for a in get_args(tp) if a is not type(None)][0]
        return _convert(inner, value, path)
    if dataclasses.is_dataclass(tp):
        if not isinstance(value, dict):
            raise ConfigError(f"{path}: expected an object, got {type(value).__name__}")
        return from_dict(tp, value, path)
    if origin is list:
        if not isinstance(value, list):
            raise ConfigError(f"{path}: expected a list")
        (inner,) = get_args(tp)
        return [_convert(inner, v, f"{path}[{i}]") for i, v in enumerate(value)]
    if origin is dict:
        if not isinstance(value, dict):
            raise ConfigError(f"{path}: expected an object")
        return dict(value)
    if tp is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{path}: expected a number, got {value!r}")
        return float(value)
    if tp is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"{path}: expected an integer, got {value!r}")
        return value
    if tp is bool:
        if not isinstance(value, bool):
            raise ConfigError(f"{path}: expected true/false, got {value!r}")
        return value
    if tp is str:
        if not isinstance(value, str):
            raise ConfigError(f"{path}: expected a string, got {value!r}")
        return value
    return value


def from_dict(cls, data: dict, path: str = ""):
    """Build dataclass ``cls`` from ``data``, rejecting unknown keys."""
    hints = get_type_hints(cls)
    names = {f.name for f in dataclasses.fields(cls)}
    unknown = sorted(set(data) - names)
    if unknown:
        raise ConfigError(
            f"{path or cls.__name__}: unknown setting(s) {unknown}; "
            f"allowed: {sorted(names)}"
        )
    kwargs = {k: _convert(hints[k], v, f"{path}.{k}" if path else k) for k, v in data.items()}
    return cls(**kwargs)


def to_dict(obj) -> dict:
    return dataclasses.asdict(obj)


def _range(path: str, value: Optional[float], lo: float, hi: float) -> None:
    if value is not None and not (lo <= value <= hi):
        raise ConfigError(f"{path}={value} is out of range [{lo}, {hi}]")


# --------------------------------------------------------------------------- #
# Edit settings
# --------------------------------------------------------------------------- #

@dataclass
class ColorSettings:
    brightness: float = 0.0          # additive, -1..1 (FFmpeg eq)
    contrast: float = 1.0            # multiplier, 0..3
    saturation: float = 1.0          # multiplier, 0..3
    gamma: float = 1.0               # 0.1..10
    exposure: float = 0.0            # EV stops, -3..3
    hue: float = 0.0                 # degrees, -180..180
    temperature: Optional[float] = None  # Kelvin 1000..40000; None = unchanged
    tint: float = 0.0                # -1 (green) .. 1 (magenta)
    red_gain: float = 1.0            # 0..2
    green_gain: float = 1.0
    blue_gain: float = 1.0
    highlights: float = 0.0          # -1..1
    shadows: float = 0.0             # -1..1
    blacks: float = 0.0              # -1..1
    whites: float = 0.0              # -1..1

    def validate(self, p: str = "edit.color") -> None:
        _range(f"{p}.brightness", self.brightness, -1, 1)
        _range(f"{p}.contrast", self.contrast, 0, 3)
        _range(f"{p}.saturation", self.saturation, 0, 3)
        _range(f"{p}.gamma", self.gamma, 0.1, 10)
        _range(f"{p}.exposure", self.exposure, -3, 3)
        _range(f"{p}.hue", self.hue, -180, 180)
        _range(f"{p}.temperature", self.temperature, 1000, 40000)
        _range(f"{p}.tint", self.tint, -1, 1)
        for c in ("red_gain", "green_gain", "blue_gain"):
            _range(f"{p}.{c}", getattr(self, c), 0, 2)
        for c in ("highlights", "shadows", "blacks", "whites"):
            _range(f"{p}.{c}", getattr(self, c), -1, 1)


@dataclass
class Perspective:
    """Corner offsets in pixels (positive = towards image centre)."""
    top_left_x: float = 0
    top_left_y: float = 0
    top_right_x: float = 0
    top_right_y: float = 0
    bottom_left_x: float = 0
    bottom_left_y: float = 0
    bottom_right_x: float = 0
    bottom_right_y: float = 0

    def is_neutral(self) -> bool:
        return all(v == 0 for v in dataclasses.astuple(self))


@dataclass
class LensCorrection:
    k1: float = 0.0   # quadratic coefficient, -1..1
    k2: float = 0.0   # quartic coefficient, -1..1

    def is_neutral(self) -> bool:
        return self.k1 == 0 and self.k2 == 0


@dataclass
class GeometrySettings:
    scale_percent: float = 100.0     # 10..400
    rotation: float = 0.0            # degrees, -360..360 (canvas size kept unless multiple of 90)
    translate_x: int = 0             # pixels, positive = right
    translate_y: int = 0             # pixels, positive = down
    crop_left: int = 0
    crop_right: int = 0
    crop_top: int = 0
    crop_bottom: int = 0
    flip_horizontal: bool = False
    flip_vertical: bool = False
    perspective: Optional[Perspective] = None
    lens_correction: Optional[LensCorrection] = None
    aspect_ratio: str = "original"   # "original" or "W:H"
    aspect_mode: str = "pad"         # "pad" (letterbox) or "crop" when aspect_ratio is set

    def validate(self, p: str = "edit.geometry") -> None:
        _range(f"{p}.scale_percent", self.scale_percent, 10, 400)
        _range(f"{p}.rotation", self.rotation, -360, 360)
        for c in ("crop_left", "crop_right", "crop_top", "crop_bottom"):
            if getattr(self, c) < 0:
                raise ConfigError(f"{p}.{c} must be >= 0")
        if self.aspect_ratio != "original" and not re.fullmatch(r"\d+:\d+", self.aspect_ratio):
            raise ConfigError(f"{p}.aspect_ratio must be 'original' or 'W:H', got {self.aspect_ratio!r}")
        if self.aspect_ratio != "original":
            w, h = (int(x) for x in self.aspect_ratio.split(":"))
            if w == 0 or h == 0:
                raise ConfigError(f"{p}.aspect_ratio components must be positive")
        if self.aspect_mode not in ("pad", "crop"):
            raise ConfigError(f"{p}.aspect_mode must be 'pad' or 'crop'")
        if self.lens_correction:
            _range(f"{p}.lens_correction.k1", self.lens_correction.k1, -1, 1)
            _range(f"{p}.lens_correction.k2", self.lens_correction.k2, -1, 1)


@dataclass
class TemporalSettings:
    speed: float = 1.0               # 0.25..4
    frame_rate: Optional[float] = None   # None = original
    trim_start: float = 0.0          # seconds removed from the start
    trim_end: float = 0.0            # seconds removed from the end
    interpolation: bool = False      # motion-interpolated frame-rate conversion
    blending: bool = False           # frame-blended frame-rate conversion
    fade_in: float = 0.0             # seconds
    fade_out: float = 0.0            # seconds

    def validate(self, p: str = "edit.temporal") -> None:
        _range(f"{p}.speed", self.speed, 0.25, 4)
        _range(f"{p}.frame_rate", self.frame_rate, 1, 240)
        for c in ("trim_start", "trim_end", "fade_in", "fade_out"):
            if getattr(self, c) < 0:
                raise ConfigError(f"{p}.{c} must be >= 0")
        if self.interpolation and self.blending:
            raise ConfigError(f"{p}: interpolation and blending are mutually exclusive")
        if (self.interpolation or self.blending) and self.frame_rate is None:
            raise ConfigError(f"{p}: interpolation/blending require an explicit frame_rate")


@dataclass
class TextureSettings:
    blur: float = 0.0                # Gaussian sigma, 0..20
    sharpen: float = 0.0             # unsharp amount, 0..3
    grain: float = 0.0               # noise strength, 0..50
    denoise: float = 0.0             # hqdn3d luma spatial strength, 0..20
    deband: bool = False
    anti_aliasing: bool = False      # not supported by available FFmpeg filters
    deinterlace: bool = False
    vignette: float = 0.0            # 0..1 (fraction of max angle PI/2)
    lut_file: Optional[str] = None   # .cube / .3dl / .dat / .m3d / .csp

    def validate(self, p: str = "edit.texture") -> None:
        _range(f"{p}.blur", self.blur, 0, 20)
        _range(f"{p}.sharpen", self.sharpen, 0, 3)
        _range(f"{p}.grain", self.grain, 0, 50)
        _range(f"{p}.denoise", self.denoise, 0, 20)
        _range(f"{p}.vignette", self.vignette, 0, 1)
        if self.blur and self.sharpen:
            raise ConfigError(f"{p}: blur and sharpen are mutually exclusive")
        if self.anti_aliasing:
            raise UnsupportedFeatureError(
                f"{p}.anti_aliasing: no suitable anti-aliasing filter is available in "
                "this FFmpeg build (nnedi requires an external weights file); feature not implemented"
            )
        if self.lut_file:
            lp = Path(self.lut_file)
            if lp.suffix.lower() not in (".cube", ".3dl", ".dat", ".m3d", ".csp"):
                raise ConfigError(f"{p}.lut_file: unsupported LUT extension {lp.suffix!r}")
            if not lp.is_file():
                raise ConfigError(f"{p}.lut_file: file not found: {lp}")


@dataclass
class EQBand:
    frequency: float          # Hz
    gain_db: float            # -24..24
    q: float = 1.0            # 0.1..20


@dataclass
class AudioEditSettings:
    gain_db: float = 0.0             # -60..24
    speed: Optional[float] = None    # None = follow video speed
    pitch_semitones: float = 0.0     # 0 = original pitch, -12..12
    eq: list[EQBand] = field(default_factory=list)   # empty = flat
    balance: float = 0.0             # -1 (left) .. 1 (right), stereo only
    fade_in: float = 0.0
    fade_out: float = 0.0
    normalize: bool = False          # EBU R128 loudnorm
    normalize_target_lufs: float = -16.0
    compress: bool = False
    compress_threshold_db: float = -18.0
    compress_ratio: float = 3.0

    def validate(self, p: str = "edit.audio") -> None:
        _range(f"{p}.gain_db", self.gain_db, -60, 24)
        _range(f"{p}.speed", self.speed, 0.25, 4)
        _range(f"{p}.pitch_semitones", self.pitch_semitones, -12, 12)
        _range(f"{p}.balance", self.balance, -1, 1)
        _range(f"{p}.normalize_target_lufs", self.normalize_target_lufs, -70, -5)
        _range(f"{p}.compress_threshold_db", self.compress_threshold_db, -60, 0)
        _range(f"{p}.compress_ratio", self.compress_ratio, 1, 20)
        for c in ("fade_in", "fade_out"):
            if getattr(self, c) < 0:
                raise ConfigError(f"{p}.{c} must be >= 0")
        for i, b in enumerate(self.eq):
            _range(f"{p}.eq[{i}].frequency", b.frequency, 20, 20000)
            _range(f"{p}.eq[{i}].gain_db", b.gain_db, -24, 24)
            _range(f"{p}.eq[{i}].q", b.q, 0.1, 20)


PROTECTED_METADATA = ("artist", "author", "copyright", "composer", "license", "creation_time")
EDITABLE_METADATA = ("title", "description", "comment", "language")


@dataclass
class MetadataSettings:
    preserve: bool = True                       # copy container metadata from source
    preserve_chapters: bool = True
    set: dict[str, str] = field(default_factory=dict)   # overrides for editable keys

    def validate(self, p: str = "edit.metadata") -> None:
        if not self.preserve:
            raise ConfigError(
                f"{p}.preserve=false is not allowed: attribution and provenance metadata "
                "must be preserved. Use 'set' to change editable fields."
            )
        for k, v in self.set.items():
            if k in PROTECTED_METADATA:
                raise ConfigError(f"{p}.set.{k}: '{k}' is attribution/provenance metadata and cannot be changed")
            if k not in EDITABLE_METADATA:
                raise ConfigError(f"{p}.set.{k}: not an editable field; allowed {list(EDITABLE_METADATA)}")
            if not isinstance(v, str):
                raise ConfigError(f"{p}.set.{k} must be a string")


@dataclass
class EditSettings:
    color: ColorSettings = field(default_factory=ColorSettings)
    geometry: GeometrySettings = field(default_factory=GeometrySettings)
    temporal: TemporalSettings = field(default_factory=TemporalSettings)
    texture: TextureSettings = field(default_factory=TextureSettings)
    audio: AudioEditSettings = field(default_factory=AudioEditSettings)
    metadata: MetadataSettings = field(default_factory=MetadataSettings)

    def validate(self) -> None:
        self.color.validate()
        self.geometry.validate()
        self.temporal.validate()
        self.texture.validate()
        self.audio.validate()
        self.metadata.validate()
        if self.audio.speed is not None and abs(self.audio.speed - self.temporal.speed) > 1e-9:
            raise UnsupportedFeatureError(
                "edit.audio.speed differs from edit.temporal.speed; this would break audio/video "
                "synchronization and is not supported. Leave audio.speed unset to follow video speed."
            )


# --------------------------------------------------------------------------- #
# Export settings
# --------------------------------------------------------------------------- #

STANDARD_SIZES = {
    "2160p": (3840, 2160), "1440p": (2560, 1440), "1080p": (1920, 1080),
    "720p": (1280, 720), "480p": (854, 480), "360p": (640, 360),
}


@dataclass
class ExportSettings:
    container: str = "mp4"            # mp4 | mov | mkv | webm
    video_codec: str = "h264"         # h264 | h265 | av1 | vp9
    rate_control: str = "crf"         # crf | cbr | vbr
    crf: int = 20
    bitrate_kbps: Optional[int] = None    # required for cbr/vbr
    max_bitrate_kbps: Optional[int] = None  # optional VBR ceiling
    preset: str = "medium"            # encoder speed preset
    bit_depth: int = 8                # 8 | 10
    resolution: str = "original"      # original | 2160p | ... | WxH
    hdr_policy: str = "preserve"      # preserve | tonemap_sdr
    audio_codec: str = "aac"          # aac | opus | pcm | none
    audio_bitrate_kbps: int = 192
    sample_rate: Optional[int] = None     # None = source if 44100/48000, else 48000
    channels: str = "original"        # original | mono | stereo | 5.1
    faststart: bool = True            # MP4/MOV only

    def validate(self, p: str = "export") -> None:
        from . import codecs  # local import to avoid cycle
        codecs.validate_export(self, p)


@dataclass
class JobConfig:
    name: str = "export"
    edit: EditSettings = field(default_factory=EditSettings)
    export: ExportSettings = field(default_factory=ExportSettings)

    def validate(self) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", self.name):
            raise ConfigError(f"job name {self.name!r} must be 1-80 chars of [A-Za-z0-9_.-]")
        self.edit.validate()
        self.export.validate()


def load_job(data: dict) -> JobConfig:
    job = from_dict(JobConfig, data, "job")
    job.validate()
    return job


def load_json(path: str | Path) -> dict:
    try:
        return json.loads(Path(path).read_text())
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path}: invalid JSON: {e}") from e


def deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k != "set":
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out
